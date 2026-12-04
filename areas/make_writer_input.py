"""Prepare a strictly dated, compact writer packet from saved provider evidence."""
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path('/home/hermes/projects/international-markets-daily/outputs/2026-10-26')
prices=json.loads((ROOT/'price-evidence.json').read_text())
treasury=json.loads((ROOT/'treasury-evidence.json').read_text())
items=[]
for sym,rec in prices['records'].items():
    # Intraday European/commodity daily bars carry the session OPEN timestamp;
    # provider regularMarketTime is the observed latest quote time.
    observed=dt.datetime.fromisoformat(rec['market_time_utc'])
    bar=dt.datetime.fromisoformat(rec['latest']['time_utc'])
    items.append({'name':rec['name'],'symbol':sym,'value':round(rec['latest']['close'],4),
                  'change_pct':round(rec['daily_pct'],2),
                  'bar_session_date':bar.astimezone(ZoneInfo(rec['exchange_timezone'])).date().isoformat(),
                  'provider_quote_utc':observed.isoformat(),
                  'prev_value':round(rec['previous']['close'],4),
                  'source':rec['source']})
packet={'edition':'2026-10-26','prices_retrieved_utc':prices['retrieved_utc'],
        'price_method':'Yahoo chart daily bar; Monday bars are provisional while market open; quote times from meta.regularMarketTime; percent vs previous bar calculated mechanically.',
        'prices':items,
        'treasury':{'date':'2026-10-23','rates_percent':treasury['latest_row'],'source':treasury['source'],
                    'method':'Official U.S. Treasury daily par yield curve; latest available at retrieval, not Monday live yields.'},
        'macro':{'source':'https://www.afp.com/en/stocks-sink-traders-brace-tech-earnings-central-bank-decisions',
                 'claims':['Policy decisions by Fed, ECB and Bank of Japan expected this week, not yet made.',
                           'Amazon, Microsoft and Alphabet earnings expected this week.']},
        'exclusions':['Brent excluded: Yahoo BZ=F quote 110.08 conflicts materially with AFP 114.90 and cannot be reconciled at publication cutoff.',
                      'No unsourced outlook, trading recommendation, issuer claims, forecasts, or forward calendar times.']}
(ROOT/'writer-evidence.json').write_text(json.dumps(packet,ensure_ascii=False,indent=2))
print(ROOT/'writer-evidence.json')
