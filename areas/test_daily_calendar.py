"""Offline checks for the daily session and evidence gate."""
from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from daily_calendar import (CalendarError, SOURCE_PATHS, SLOT_PUBLISHERS,
                            load_evidence, market_session, select_sessions, validate_evidence)


def day(value):
    return date.fromisoformat(value)


class SessionsTest(unittest.TestCase):
    def test_november_25_normal_morning(self):
        plan = select_sessions(day('2026-11-25'))
        self.assertEqual(plan.cutoff.isoformat(), '2026-11-25T08:40:00+02:00')
        for venue in ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON'):
            self.assertEqual(plan.completed[venue].day, day('2026-11-24'))
            self.assertEqual(plan.comparison[venue].day, day('2026-11-23'))
        self.assertEqual(plan.completed['XTKS'].close_athens.isoformat(), '2026-11-25T08:30:00+02:00')

    def test_thanksgiving_and_early_close_do_not_shift_europe(self):
        self.assertIsNone(select_sessions(day('2026-11-26')).current['XNYS'])
        friday = select_sessions(day('2026-11-27'))
        self.assertEqual(friday.completed['XNYS'].day, day('2026-11-25'))
        self.assertEqual(friday.completed['XETR'].day, day('2026-11-26'))
        us = friday.current['XNYS']
        assert us is not None
        self.assertTrue(us.shortened)
        self.assertEqual(us.close_athens.isoformat(), '2026-11-27T20:00:00+02:00')
        monday = select_sessions(day('2026-11-30'))
        self.assertEqual(monday.completed['XNYS'], friday.current['XNYS'])
        self.assertEqual(monday.comparison['XNYS'].day, day('2026-11-25'))
        self.assertEqual(monday.comparison['XETR'].day, day('2026-11-26'))
        before = select_sessions(day('2026-11-27'), as_of=datetime.fromisoformat('2026-11-27T19:59:59+02:00'))
        self.assertEqual(before.completed['XNYS'].day, day('2026-11-25'))
        at = select_sessions(day('2026-11-27'), as_of=datetime.fromisoformat('2026-11-27T18:00:00+00:00'))
        self.assertEqual(at.completed['XNYS'], friday.current['XNYS'])

    def test_dst_and_japanese_holiday(self):
        summer = select_sessions(day('2026-07-08'))
        tokyo = summer.current['XTKS']
        assert tokyo is not None
        self.assertEqual(tokyo.close_athens.isoformat(), '2026-07-08T09:30:00+03:00')
        self.assertEqual(summer.completed['XTKS'].day, day('2026-07-07'))
        holiday = select_sessions(day('2026-11-23'))
        self.assertIsNone(holiday.current['XTKS'])
        self.assertEqual(holiday.completed['XTKS'].day, day('2026-11-20'))
        mismatched_dst = market_session('XNYS', day('2026-03-16'))
        assert mismatched_dst is not None
        self.assertEqual(mismatched_dst.close_athens.isoformat(), '2026-03-16T22:00:00+02:00')

    def test_hong_kong_intraday_and_korea_csat_are_not_final(self):
        normal = select_sessions(day('2026-11-25'))
        self.assertEqual(normal.completed['XKRX'].day, day('2026-11-25'))
        self.assertEqual(normal.completed['XHKG'].day, day('2026-11-24'))
        kospi = select_sessions(day('2026-11-19'))
        self.assertEqual(kospi.completed['XKRX'].day, day('2026-11-18'))
        self.assertEqual(kospi.completed['XTKS'].day, day('2026-11-19'))

    def test_regional_disagreement_at_year_end_and_historic_thanksgiving(self):
        historic = select_sessions(day('2025-12-01'))
        self.assertEqual(historic.completed['XNYS'].day, day('2025-11-28'))
        self.assertEqual(historic.comparison['XNYS'].day, day('2025-11-26'))
        jan = select_sessions(day('2026-01-02'))
        self.assertEqual(jan.completed['SX5E'].day, day('2025-12-31'))
        self.assertEqual(jan.completed['XETR'].day, day('2025-12-30'))

    def test_unverified_year_and_naive_cutoff_fail(self):
        with self.assertRaises(CalendarError):
            select_sessions(day('2028-11-27'))
        with self.assertRaises(CalendarError):
            select_sessions(day('2026-11-25'), as_of=datetime(2026, 11, 25, 8, 40))


# These are synthetic evidence records, not an approved real 25 Nov edition.
# BEA schedule timing is separately probed against its official JSON.


def packet(issue='2026-11-25'):
    plan = select_sessions(day(issue))
    answer = {'issue_date': issue, 'coverage': {}, 'events': [], 'rationales': []}
    for slot, publishers in SLOT_PUBLISHERS.items():
        when, region = slot.split('.')
        venue = 'XNYS' if region == 'US' else 'SX5E'
        if when == 'watch' and region == 'US' and plan.current[venue] is None:
            continue  # closure is determined independently; no event attestation for this slot
        target = issue if when == 'watch' else plan.completed[venue].day.isoformat()
        answer['coverage'][slot] = {'status': 'reviewed', 'date': target, 'sources': [
            source(publisher, target, issue=issue) for publisher in publishers]}
    return answer


def source(publisher, target, *, issue='2026-11-25', excerpt='Dated scope checked by reviewer'):
    return {'publisher': publisher, 'url': SOURCE_PATHS[publisher][0], 'date': target,
            'checked_at': issue + 'T08:35:00+02:00', 'excerpt': excerpt}


def pce():
    return {'id': 'pce', 'slot': 'watch.US', 'name': 'Personal Income and Outlays',
            'period': 'October 2026', 'unit': '%',
            'source_at': '2026-11-25T08:30:00-05:00', 'athens_at': '2026-11-25T15:30:00+02:00',
            'source': source('BEA', '2026-11-25', excerpt='Personal Income and Outlays, October 2026, at 8:30 AM ET'),
            'prior': {'value': '3.1', 'source': source('BEA', '2026-10-29', excerpt='3.1 percent')},
            'consensus': {'value': '3.2', 'source': source('BEA', '2026-11-24', excerpt='3.2 percent')}}


def prior_eu():
    return {'id': 'ifo', 'slot': 'previous.EU', 'name': 'ifo Business Climate',
            'period': 'November 2026', 'unit': 'index points',
            'source_at': '2026-11-24T10:30:00+01:00', 'athens_at': '2026-11-24T11:30:00+02:00',
            'source': source('ifo', '2026-11-24', excerpt='ifo Business Climate November 2026 90.6'),
            'actual': {'value': '90.6', 'source': source('ifo', '2026-11-24', excerpt='90.6 points')}}


def census_trade():
    """Census advance trade: prior from the issuer, consensus from Econoday."""
    return {'id': 'trade', 'slot': 'watch.US',
            'name': 'Advance Economic Indicators Report', 'period': 'October 2026',
            'unit': '$ billion, goods deficit',
            'source_at': '2026-11-27T08:30:00-05:00', 'athens_at': '2026-11-27T15:30:00+02:00',
            'source': source('Census', '2026-11-27',
                             excerpt='Advance Economic Indicators Report November 27, 2026 8:30 AM '
                                     'October 2026'),
            'prior': {'value': '134.9',
                      'source': source('Census', '2026-10-28',
                                      excerpt='The international trade deficit was $134.9 billion in September')},
            'consensus': {'value': '133.0',
                          'source': {'publisher': 'Econoday',
                                     'url': 'https://global.econoday.com/byevent?fid=671240&year=2026&lid=0',
                                     'date': '2026-11-27',
                                     'checked_at': '2026-11-27T08:20:00+02:00',
                                     'excerpt': 'Goods trade deficit expected at another yawning $133.0 billion'}}}


class EvidenceTest(unittest.TestCase):
    def test_current_and_previous_have_separate_validated_outputs(self):
        data = packet()
        data['events'] = [prior_eu(), pce()]
        data['lead'] = 'pce'
        result = validate_evidence(day('2026-11-25'), data)
        self.assertEqual(result['lead'], 'pce')
        self.assertEqual([e['id'] for e in result['watch']], ['pce'])
        self.assertEqual([e['id'] for e in result['previous']], ['ifo'])

    def test_cannot_read_legacy_or_missing_input_as_no_events(self):
        with self.assertRaises(CalendarError):
            validate_evidence(day('2026-11-25'), {'watch_first': ['Unverified headline']})
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'evidence.json'
            with self.assertRaisesRegex(CalendarError, 'evidence.json'):
                load_evidence(day('2026-11-25'), path)
            path.write_text(json.dumps(packet()), encoding='utf-8')
            self.assertEqual(load_evidence(day('2026-11-25'), path)['watch'], [])
            path.write_text('{"issue_date":"2026-11-25","issue_date":"2026-11-25"}', encoding='utf-8')
            with self.assertRaisesRegex(CalendarError, 'duplicate'):
                load_evidence(day('2026-11-25'), path)

    def test_no_us_item_for_us_closed_issue_but_previous_us_is_allowed(self):
        issue = '2026-11-26'
        data = packet(issue)
        previous = pce()
        previous['slot'] = 'previous.US'
        previous['actual'] = {'value': '3.0', 'source': source('BEA', '2026-11-25', issue=issue, excerpt='3.0 percent')}
        data['events'] = [previous]
        result = validate_evidence(day(issue), data)
        self.assertEqual(result['coverage']['watch.US']['status'], 'market_closed')
        self.assertEqual(result['previous'][0]['id'], 'pce')
        previous['slot'] = 'watch.US'
        with self.assertRaisesRegex(CalendarError, 'closed'):
            validate_evidence(day(issue), data)

    def test_non_equivalent_athens_time_and_wrong_slot_date_fail(self):
        for updates in ({'athens_at': '2026-11-25T14:30:00+02:00'}, {'slot': 'previous.US'},
                        {'athens_at': '2026-11-25T16:30:00+03:00'},
                        {'source_at': '2026-11-25T08:30:00-04:60'}):
            with self.subTest(updates=updates):
                data = packet()
                data['events'] = [pce() | updates]
                data['lead'] = 'pce'
                with self.assertRaises(CalendarError):
                    validate_evidence(day('2026-11-25'), data)

    def test_prior_and_consensus_require_exact_publisher_provenance(self):
        data = packet()
        data['lead'] = 'pce'
        for field in ('prior', 'consensus'):
            for missing in (True, False):
                row = pce()
                if missing:
                    del row[field]
                else:
                    row[field]['source']['url'] = 'https://www.bea.gov.example.org/news/schedule'
                data['events'] = [row]
                with self.subTest(field=field, missing=missing), self.assertRaises(CalendarError):
                    validate_evidence(day('2026-11-25'), data)

    def test_unavailable_requires_external_permission_and_cannot_contain_events(self):
        data = packet()
        data['coverage']['watch.US'] = {'status': 'unavailable', 'date': '2026-11-25',
                                         'reason': 'BEA schedule could not be confirmed'}
        with self.assertRaises(CalendarError):
            validate_evidence(day('2026-11-25'), data)
        result = validate_evidence(day('2026-11-25'), data, optional_slots={'watch.US'})
        self.assertEqual(result['coverage']['watch.US']['status'], 'unavailable')
        data['events'] = [pce()]
        data['lead'] = 'pce'
        with self.assertRaises(CalendarError):
            validate_evidence(day('2026-11-25'), data, optional_slots={'watch.US'})

    def test_missing_publisher_is_not_reviewed_empty(self):
        data = packet()
        data['coverage']['previous.EU']['sources'].pop()
        with self.assertRaisesRegex(CalendarError, 'coverage'):
            validate_evidence(day('2026-11-25'), data)

    def test_early_close_previous_slot_stays_on_the_completed_regional_day(self):
        issue = '2026-11-27'
        result = validate_evidence(day(issue), packet(issue))
        coverage = result['coverage']
        self.assertEqual(coverage['watch.US']['status'], 'reviewed')
        self.assertEqual(coverage['previous.US']['date'], '2026-11-25')
        self.assertEqual(coverage['previous.EU']['date'], '2026-11-26')
        # A separate late review must not relabel today's release as a prior print.
        late = datetime.fromisoformat('2026-11-27T21:00:00+02:00')
        self.assertEqual(validate_evidence(day(issue), packet(issue), as_of=late)['coverage'], coverage)

    def test_print_after_edition_cutoff_and_unmatched_number_fail(self):
        for field, updates in [('source', {'checked_at': '2026-11-25T08:41:00+02:00'}),
                               ('consensus', {'excerpt': '13.25 percent, not the number asserted'})]:
            with self.subTest(field=field):
                data = packet()
                row = pce()
                (row['source'] if field == 'source' else row[field]['source']).update(updates)
                data['events'], data['lead'] = [row], row['id']
                with self.assertRaises(CalendarError):
                    validate_evidence(day('2026-11-25'), data)

    def test_required_rationale_needs_event_name_dated_source_and_exact_session(self):
        data = packet()
        required = {'^IXIC': 'XNAS'}
        with self.assertRaisesRegex(CalendarError, 'rationale'):
            validate_evidence(day('2026-11-25'), data, required_rationale=required)
        catalyst = {'symbol': '^IXIC', 'venue': 'XNAS', 'event': 'Fed testimony',
                    'event_at': '2026-11-24T18:30:00+02:00', 'reason': 'Sourced attribution',
                    'source': source('Fed', '2026-11-24', excerpt='Fed testimony and linkage')}
        data['rationales'] = [catalyst]
        self.assertEqual(validate_evidence(day('2026-11-25'), data, required_rationale=required)['rationales'][0],
                         catalyst)
        for field, value in [('event_at', '2026-11-25T18:30:00+02:00'), ('event_at', '2026-11-24T23:01:00+02:00'),
                             ('event', ''), ('source', {'publisher': 'Fed'})]:
            data['rationales'] = [catalyst | {field: value}]
            with self.subTest(field=field, value=value), self.assertRaises(CalendarError):
                validate_evidence(day('2026-11-25'), data, required_rationale=required)

    def test_consensus_may_cite_econoday_but_prior_and_actual_may_not(self):
        issue = '2026-11-27'
        data = packet(issue)
        row = census_trade()
        data['events'], data['lead'] = [row], row['id']
        self.assertEqual(validate_evidence(day(issue), data)['watch'][0]['id'], 'trade')

        econoday = row['consensus']['source']
        wrong_prior = census_trade()
        wrong_prior['prior']['source'] = econoday
        data['events'] = [wrong_prior]
        # An Econoday URL outside `consensus` is rejected outright.
        with self.assertRaisesRegex(CalendarError, 'prior'):
            validate_evidence(day(issue), data)

        wrong_actual = pce()
        wrong_actual['slot'] = 'previous.US'
        wrong_actual['actual'] = {'value': '3.0', 'source': econoday}
        data['events'], data['lead'] = [wrong_actual], None
        with self.assertRaisesRegex(CalendarError, 'actual'):
            validate_evidence(day(issue), data)

        off_path = census_trade()
        off_path['consensus']['source']['url'] = 'https://global.econoday.com.example.org/byevent'
        data['events'] = [off_path]
        with self.assertRaisesRegex(CalendarError, 'allowed official publisher path'):
            validate_evidence(day(issue), data)

    def test_bea_adapter_only_confirms_an_explicit_scheduled_series(self):
        from daily_calendar import bea_release_time

        # Reduced excerpt of BEA's official release_dates.json, fetched 25 Nov.
        schedule = {'Personal Income and Outlays': {'release_dates': ['2026-11-25T13:30:00+00:00']}}
        name = 'Personal Income and Outlays'
        self.assertEqual(bea_release_time(schedule, name, day('2026-11-25')).isoformat(),
                         '2026-11-25T15:30:00+02:00')
        with self.assertRaises(CalendarError):
            bea_release_time(schedule, name, day('2026-11-26'))
        schedule[name]['release_dates'].append('2026-11-25T15:00:00+00:00')
        with self.assertRaises(CalendarError):
            bea_release_time(schedule, name, day('2026-11-25'))


if __name__ == '__main__':
    unittest.main()
