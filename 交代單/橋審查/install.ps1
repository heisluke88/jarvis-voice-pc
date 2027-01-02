# 裝橋：停掉舊信箱、開新的、設好開機自動打開。舊程式一個字都不改，可以換回
$ErrorActionPreference='Stop'
$safe=$PSScriptRoot
$cfg=Get-Content -Raw -Encoding UTF8 (Join-Path $safe '裝橋.json') | ConvertFrom-Json
$startup=if($env:BRIDGE_STARTUP){$env:BRIDGE_STARTUP}else{[Environment]::GetFolderPath('Startup')}
$pat='ChengYiMailbox|mailbox\.mjs'
$keep=Join-Path $safe '舊版'
$rec=Join-Path $keep '紀錄.json'
$result=Join-Path $safe '裝橋結果.txt'
function Say($s){Write-Host $s; Add-Content -Encoding UTF8 $result $s}
function Stop-Now($s){Say $s; if(-not $env:BRIDGE_NOPAUSE){Read-Host '按 Enter 關掉'}; exit 1}
Set-Content -Encoding UTF8 $result (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
try{
  $mine=[regex]::Escape($safe)
  $old=@(Get-CimInstance Win32_Process -Filter "Name='node.exe' or Name='wscript.exe'" | Where-Object { $_.CommandLine -match $pat -and $_.CommandLine -notmatch $mine })
  $node=@($old | Where-Object { $_.Name -eq 'node.exe' -and $_.ExecutablePath -and $_.ExecutablePath -notmatch 'WindowsApps' } | ForEach-Object { $_.ExecutablePath })[0]
  if(-not $node){$c=Get-Command node.exe -ErrorAction SilentlyContinue; if($c){$node=$c.Source}}
  if(-not $node){Stop-Now '沒裝成：電腦裡找不到 node，什麼都沒改。請截圖給 Claude。'}
  New-Item -ItemType Directory -Force (Join-Path $keep '開機') | Out-Null
  $log=@{links=@();tasks=@();runs=@();procs=@()}
  if(Test-Path $rec){$j=Get-Content -Raw -Encoding UTF8 $rec | ConvertFrom-Json; foreach($k in @('links','tasks','runs','procs')){$log[$k]=@($j.$k)}}
  function Save-Log{$log | ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 $rec}

  # 舊的開機自動打開：啟動資料夾、排程、登錄
  $sh=New-Object -ComObject WScript.Shell
  foreach($f in @(Get-ChildItem -File $startup -ErrorAction SilentlyContinue)){
    if($f.Name -eq '橙藝的橋.vbs'){continue}
    if($f.Extension -eq '.lnk'){
      # 這個元件開不了有些文字的路徑，先抄成英文檔名再讀
      $tmp=Join-Path $env:TEMP ('cy-' + [guid]::NewGuid().ToString('N') + '.lnk'); Copy-Item $f.FullName $tmp; $l=$sh.CreateShortcut($tmp); $text="$($l.TargetPath) $($l.Arguments)"; Remove-Item -Force $tmp}
    elseif($f.Extension -match '^\.(vbs|cmd|bat|ps1)$'){$text=Get-Content -Raw $f.FullName}
    else{continue}
    if($text -match $pat){Move-Item -Force $f.FullName (Join-Path $keep "開機\$($f.Name)"); $log.links=@($log.links)+$f.Name; Save-Log; Say "收起舊的開機捷徑：$($f.Name)"}
  }
  if(-not $env:BRIDGE_STARTUP){
    foreach($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)){
      $a=($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join ' '
      if($a -match $pat -and $t.State -ne 'Disabled'){Disable-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath | Out-Null; $log.tasks=@($log.tasks)+@{name=$t.TaskName;path=$t.TaskPath}; Save-Log; Say "停用舊排程：$($t.TaskName)"}
    }
    $rk='HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $p=Get-ItemProperty $rk -ErrorAction SilentlyContinue
    if($p){foreach($v in $p.PSObject.Properties){if($v.Name -notlike 'PS*' -and "$($v.Value)" -match $pat){$log.runs=@($log.runs)+@{name=$v.Name;value="$($v.Value)"}; Save-Log; Remove-ItemProperty $rk -Name $v.Name; Say "收起舊的開機設定：$($v.Name)"}}}
  }

  # 停掉舊的（先停看門，再停信箱）
  foreach($p in @($old | Sort-Object { if($_.Name -eq 'wscript.exe' -or $_.CommandLine -match 'watch\.mjs'){0}else{1} })){
    if(@($log.procs) -notcontains $p.CommandLine){$log.procs=@($log.procs)+$p.CommandLine; Save-Log}
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue; Say '停掉舊信箱'
  }

  # 新的：開機自動打開，現在就開
  $q='"'
  $cmd="$q$node$q $q$(Join-Path $safe 'watch.mjs')$q $q$($cfg.root)$q"
  $vbs=Join-Path $safe 'run.vbs'
  Set-Content -Encoding Unicode $vbs ('CreateObject("WScript.Shell").Run "' + $cmd.Replace('"','""') + '", 0, False')
  Copy-Item -Force $vbs (Join-Path $startup '橙藝的橋.vbs')
  $t0=Get-Date
  Start-Process (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList "$q$vbs$q"
  $beat=Join-Path $cfg.root '開著.txt'
  for($i=0;$i -lt 45;$i++){
    Start-Sleep 1
    if((Test-Path $beat) -and (Get-Item $beat).LastWriteTime -gt $t0 -and (Get-Content -Raw -Encoding UTF8 $beat).Contains($cfg.ver)){
      Say '裝好了，新的橋開著。'
      $qr=Join-Path $safe '掃我.html'
      if(-not $env:BRIDGE_NOPAUSE -and (Test-Path $qr) -and (Get-Content -Raw -Encoding UTF8 $qr) -match 'svg'){Start-Process $qr}
      if(-not $env:BRIDGE_NOPAUSE){Read-Host '按 Enter 關掉'}
      exit 0
    }
  }
  Stop-Now '新的橋沒有開起來。請截圖給 Claude；要回到原本的，雙擊同一個資料夾的「換回舊版」。'
}catch{Stop-Now "裝到一半出錯：$($_.Exception.Message)。請截圖給 Claude；要回到原本的，雙擊「換回舊版」。"}
