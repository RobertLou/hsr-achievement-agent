# Currency War A0 reroll: from boss-faction screen -> enter 1-1 -> exit door (95,75) -> abandon -> restart -> boss-faction screen
python scripts/nav_ctrl.py click:1900,1264 sleep:3500 click:1680,1280 sleep:6500 click:95,75 sleep:1200 click:1180,990 sleep:4200 click:1280,1140 sleep:1500 click:1280,1140 sleep:1500 click:1280,1140 sleep:1500 click:1280,1140 sleep:2500 click:2040,1280 sleep:1500 click:400,560 sleep:800 click:2040,1280 sleep:1800 click:2160,1280 sleep:4800 | Out-Null
python scripts/observe.py --save --json | Out-Null
"done"
