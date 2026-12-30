$ErrorActionPreference = 'Stop'
$key = Join-Path $env:USERPROFILE '.ssh\classics_deploy'
$known = if ($env:KG_SSH_KNOWN_HOSTS) { $env:KG_SSH_KNOWN_HOSTS } else { Join-Path $PSScriptRoot 'known_hosts' }
$page = Join-Path $PSScriptRoot 'index.html'
$expected = '305fe89b29cb19f9ec1bd2bbfcd6dee1229b22a2da896061f5f74efaadc30f93'
if ((Get-FileHash -LiteralPath $page).Hash -ne $expected) { throw 'Unexpected local homepage version.' }
$upload = 'homepage-' + [guid]::NewGuid().ToString('N') + '.html'
$server = 'ubuntu@192.144.179.107'
$opts = @('-i', $key, '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes', '-o', "UserKnownHostsFile=$known")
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
test "$(sed 's/\r$//' index.html | sha256sum | cut -d' ' -f1)" = 0cfcf1e0e49b73f2fc0c80adf01d4c32fb51278fa6e86fed42de55923a33d288 || { echo 'Live homepage changed. Stopping.'; exit 2; }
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
if ($live.Content -notmatch 'id="expand-visible"') { throw 'Public homepage verification failed.' }
$after = Invoke-RestMethod 'https://www.brafe.online/api/stats'
'Before:'
$before | Format-Table title,nodes,edges,facts
'After:'
$after | Format-Table title,nodes,edges,facts
'Verified: public homepage contains the expansion button.'
