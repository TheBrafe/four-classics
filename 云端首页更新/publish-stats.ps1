$ErrorActionPreference = 'Stop'
$key = Join-Path $env:USERPROFILE '.ssh\classics_deploy'
$known = if ($env:KG_SSH_KNOWN_HOSTS) { $env:KG_SSH_KNOWN_HOSTS } else { Join-Path $PSScriptRoot 'known_hosts' }
$page = Join-Path $PSScriptRoot 'index-fast.html'
$expected = '60ae5991fb304a61eccc2a13618e655752c78a916e09a89f14b87a3975081918'
if ((Get-FileHash -LiteralPath $page).Hash -ne $expected) { throw 'Unexpected local homepage version.' }
$upload = 'homepage-' + [guid]::NewGuid().ToString('N') + '.html'
$server = 'ubuntu@192.144.179.107'
$opts = @('-o','BatchMode=yes','-o','ConnectTimeout=12','-i', $key, '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes', '-o', "UserKnownHostsFile=$known")
$before = Invoke-RestMethod 'https://www.brafe.online/api/stats'
& scp.exe @opts $page ("${server}:~/" + $upload)
if ($LASTEXITCODE) { throw 'Upload failed. Live homepage unchanged.' }
$remote = @'
set -eu
cd "$HOME/classics-ubuntu/site"
src="$HOME/UPLOAD_NAME"
trap 'rm -f -- "$src"' EXIT
test "$(sha256sum "$src" | cut -d' ' -f1)" = EXPECTED_HASH
if cmp -s "$src" index.html; then echo 'Homepage already installed.'; exit 0; fi
test "$(sha256sum index.html | cut -d' ' -f1)" = 33f69ee809448ddcf98e8ab30a00029e4d69e9a0298f47e28a4259663bed286d || { echo 'Live homepage changed. Stopping.'; exit 2; }
run=''
if ! test -w .; then run='sudo -n'; fi
backup="index.html.before-$(date -u +%Y%m%dT%H%M%SZ)-$$"
$run cp -p -- index.html "$backup"
tmp=$($run mktemp .homepage-XXXXXXXX)
trap 'rm -f -- "$src"; $run rm -f -- "$tmp"' EXIT
$run install -m 0644 "$src" "$tmp"
$run mv -fT "$tmp" index.html
echo "Backup: $PWD/$backup"
'@
$remote = $remote.Replace('UPLOAD_NAME',$upload).Replace('EXPECTED_HASH',$expected).Replace("`r",'')
$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remote))
& ssh.exe @opts $server "echo $encoded | base64 -d | bash"
if ($LASTEXITCODE) { throw 'Remote publication failed. See message above.' }
$live = Invoke-WebRequest -UseBasicParsing ('https://www.brafe.online/?verify=' + $upload)
if ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($live.Content))) -ne $expected -or $live.Content -notmatch 'id="stats-books"') { throw 'Public homepage verification failed.' }
$after = Invoke-RestMethod 'https://www.brafe.online/api/stats'
'Before:'
$before | Format-Table title,nodes,edges,facts
'After:'
$after | Format-Table title,nodes,edges,facts
'Verified public homepage hash and book statistics panel.'
