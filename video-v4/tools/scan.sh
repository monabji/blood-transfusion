#!/bin/bash
# scan.sh film.mp4 : the flash check, listing every span over the limit
cd ~/.cache/transfusion-video/bloodshot; ./scripts/bloodshot qa --video $1 --max-flashes 3 --json 2>/dev/null | python3 -c "
import json,sys
d=json.load(sys.stdin)['picture']; print('passed',d['passed'],'violations',d['flash_violations'],'warnings',d['flash_warnings'])
for s in d['flash_spans']:
  if not s['warning']: print(s['start_frame'],s['end_frame'],s['kind'],s['scope'],s['peak_flashes_per_s'],round(s['peak_area_frac'],2),list(s['bbox'].values()))"
