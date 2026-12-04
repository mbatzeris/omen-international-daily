#!/bin/bash
# Slow FRED re-archive: one series per 25s, http1.1
cd /home/hermes/projects/international-markets-daily
for s in DGS3MO DGS2 DGS5 DGS10 DGS30 T10Y2Y BAMLC0A0CM BAMLH0A0HYM2 DEXUSEU DEXJPUS; do
  curl -s --max-time 45 --http1.1 -A "Mozilla/5.0" "https://fred.stlouisfed.org/graph/fredgraph.csv?id=$s" -o outputs/2026-10-29/fred-$s.csv
  echo "$s exit:$? size:$(wc -c < outputs/2026-10-29/fred-$s.csv)"
  sleep 25
done
echo ALLDONE
