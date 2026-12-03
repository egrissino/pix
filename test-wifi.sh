
V=/tmp/claude-1000/-home-evan-Documents-Programming-pix/1da9e420-966e-4e56-b5d3-196eaf910322/scratchpad/pmd/bin/python
sudo systemctl start usbmuxd
$V scripts/iphone_wifi_pull.py pair
$V scripts/iphone_wifi_pull.py check
$V scripts/iphone_wifi_pull.py pull --dest ~/iphone-test --dry-run
$V scripts/iphone_wifi_pull.py pull --dest ~/iphone-test --limit 20