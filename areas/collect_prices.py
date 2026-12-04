"""Fetch dated public Yahoo chart observations for the International Markets run.
Output includes raw API payload, request URL, UTC bar time and provider timezone.
A failed required quote exits nonzero. No extrapolation or computed market claims.
"""
import datetime as dt
import json
import sys
from pathlib import Path
from urllib.parse import quote
import requests

ASSETS={
    '^GSPC':'S&P 500','^DJI':'Dow Jones','^IXIC':'Nasdaq Composite',
    '^GDAXI':'DAX','^FCHI':'CAC 40','^FTSE':'FTSE 100',
    '^STOXX':'STOXX 600','^STOXX50E':'Euro STOXX 50',
    '^N225':'Nikkei 225','^HSI':'Hang Seng',
    'BZ=F':'Brent futures','CL=F':'WTI futures','GC=F':'Gold futures',
    'EURUSD=X':'EUR/USD','JPY=X':'USD/JPY'
}

def fetch(symbol):
    url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol,safe='')+'?range=10d&interval=1d'
    response=requests.get(url,headers={'User-Agent':'Mozilla/5.0 (compatible; market-report-research/1.0)'},timeout=20)
    response.raise_for_status()
    raw=response.json(); result=raw['chart']['result'][0]
    q=result['indicators']['quote'][0]['close']; ts=result['timestamp']
    valid=[{'time_utc':dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat(),
            'close':v} for t,v in zip(ts,q) if v is not None]
    if len(valid)<2: raise ValueError(symbol+' has fewer than two bars')
    meta=result['meta']; latest=valid[-1]; previous=valid[-2]
    return {'symbol':symbol,'name':ASSETS[symbol],'source':url,
            'exchange_timezone':meta.get('exchangeTimezoneName'),
            'market_time_utc':dt.datetime.fromtimestamp(meta['regularMarketTime'],dt.timezone.utc).isoformat() if meta.get('regularMarketTime') else None,
            'market_state':meta.get('marketState'),'latest':latest,'previous':previous,
            'daily_pct':round((latest['close']/previous['close']-1)*100,4),
            'raw':raw}

def main(out):
    run={'retrieved_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'records':{},'errors':{}}
    for symbol in ASSETS:
        try: run['records'][symbol]=fetch(symbol)
        except Exception as exc: run['errors'][symbol]=f'{type(exc).__name__}: {exc}'
        print(symbol,'OK' if symbol in run['records'] else run['errors'][symbol],file=sys.stderr)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(run,ensure_ascii=False,indent=2),encoding='utf-8')
    print(out)
    if any(x not in run['records'] for x in ('^GSPC','^DJI','^IXIC','^GDAXI','^FCHI','^FTSE','EURUSD=X')):
        raise SystemExit('Required observation missing; report must not publish')

if __name__=='__main__': main(Path(sys.argv[1]))
