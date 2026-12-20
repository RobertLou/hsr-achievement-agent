# Currency War A0 reroll: from boss-faction screen -> abandon -> restart -> boss-faction screen
python scripts/nav_ctrl.py click:1900,1264 wait:3500 click:1280,900 wait:3500 click:1177,778 wait:800 click:1330,1286 wait:4500 click:1280,900 wait:1500 key:escape wait:1500 click:916,970 wait:3500 click:1177,1174 wait:2500 click:1177,1174 wait:2500 click:1177,1174 wait:3500 click:1973,1274 wait:3500 click:300,554 wait:1500 click:2027,1258 wait:3500 click:2093,1264 wait:4500 | Out-Null
python scripts/observe.py --save --json | Out-Null
"done"
