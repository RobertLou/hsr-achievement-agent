param([int]$Start = 0, [int]$Count = 8, [int]$Fixed = -1)
# Cells: 4 cols x 5 rows (skip first = March 7th), then scroll page. Format "x,y" or "S:x,y" (scroll first)
$xs = 143,321,499,677; $ys = 320,530,740,950,1160
$cells = @()
for ($r = 0; $r -lt 5; $r++) { for ($c = 0; $c -lt 4; $c++) { if ($r -eq 0 -and $c -eq 0) { continue }; $cells += ,@($xs[$c], $ys[$r], 0) } }
# after scrolling one page (new rows appear at bottom)
foreach ($y in 740,950,1160) { foreach ($x in $xs) { $cells += ,@($x, $y, 1) } }
$drag = "drag:400,1000,2200,1000,400 sleep:500"
$end = [Math]::Min($Start + $Count, $cells.Count)
for ($i = $Start; $i -lt $end; $i++) {
  $cell = if ($Fixed -ge 0) { $cells[$Fixed] } else { $cells[$i] }
  $args1 = @("scripts/nav_ctrl.py") + (($drag + " ") * 7).Trim().Split(" ") + @("click:880,800","sleep:2500","click:1955,1155","sleep:600")
  if ($cell[2] -eq 1) { $args1 += @("drag:350,1100,350,350,600","sleep:600") }
  $args1 += @("click:$($cell[0]),$($cell[1])","sleep:700")
  $args1 += @("--save-observe")
  python @args1 | Out-Null
  Copy-Item cache/observe/latest.jpg "cache/tea_iter_$i.jpg" -Force
  $r = python scripts/tasks/tea_battle_once.py | ConvertFrom-Json
  "idx $i cell=$($cell[0]),$($cell[1]),$($cell[2]) tea_cast=$($r.tea_cast) won=$($r.won) exited=$($r.exited) stopped=$($r.stopped) ach=$($r.ach_hits.Count)"
  if ($false) { "ACHIEVEMENT_UNLOCKED!"; break }
  if (-not ($r.won -and $r.exited)) { "STOP: abnormal"; break }
}




