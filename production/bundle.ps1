param([string]$Revision = 'HEAD')
$ErrorActionPreference='Stop'
$rev=git rev-parse --verify "$Revision^{commit}"
if ($LASTEXITCODE -or $rev -notmatch '^[a-f0-9]{40}$') {throw 'revision'}
$target="runtime/deploy/$rev"
New-Item -ItemType Directory -Force $target | Out-Null
git archive -o "$target/app.tar" $rev production web/app.js web/index.html web/style.css
if ($LASTEXITCODE) {throw 'archive'}
git -C ../trading-server archive -o "../strategy-server/$target/client.tar" 46f2dfbdf3b5398cd16ed298dfc0e314376361c0 src/trading_server/bootstrap.py src/trading_server/client.py src/trading_server/strategy_protocol.py src/trading_server/strategy_identity.py
if ($LASTEXITCODE) {throw 'client'}
tar xf "$target/app.tar" -C $target
tar xf "$target/client.tar" --strip-components=1 -C $target
tar czf "runtime/deploy/$rev.tgz" -C $target production web trading_server
if ($LASTEXITCODE) {throw 'package'}
