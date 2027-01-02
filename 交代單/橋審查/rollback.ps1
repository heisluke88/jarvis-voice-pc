# 換回原本的信箱
$ErrorActionPreference='Stop'
$safe=$PSScriptRoot
$startup=if($env:BRIDGE_STARTUP){$env:BRIDGE_STARTUP}else{[Environment]::GetFolderPath('Startup')}
$keep=Join-Path $safe '舊版'
$rec=Join-Path $keep '紀錄.json'
function Done($s){Write-Host $s; if(-not $env:BRIDGE_NOPAUSE){Read-Host '按 Enter 關掉'}}
try{
  if(-not (Test-Path $rec)){Done '沒有舊版紀錄，什麼都沒改。'; exit 1}
  $log=Get-Content -Raw -Encoding UTF8 $rec | ConvertFrom-Json
  Remove-Item -Force (Join-Path $startup '橙藝的橋.vbs') -ErrorAction SilentlyContinue
  $mine=[regex]::Escape($safe)
  $now=@(Get-CimInstance Win32_Process -Filter "Name='node.exe' or Name='wscript.exe'" | Where-Object { $_.CommandLine -match $mine })
  foreach($p in @($now | Sort-Object { if($_.CommandLine -match 'mailbox\.mjs'){1}else{0} })){Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue}
  foreach($n in @($log.links)){if($n){$f=Join-Path $keep "開機\$n"; if(Test-Path $f){Move-Item -Force $f (Join-Path $startup $n)}}}
  foreach($t in @($log.tasks)){if($t.name){Enable-ScheduledTask -TaskName $t.name -TaskPath $t.path | Out-Null}}
  foreach($r in @($log.runs)){if($r.name){Set-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name $r.name -Value $r.value}}
  foreach($c in @($log.procs)){if($c){Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$c} | Out-Null}}
  Remove-Item -Force $rec
  Done '換回舊版了。'
}catch{Done "換回時出錯：$($_.Exception.Message)。請截圖給 Claude。"; exit 1}
