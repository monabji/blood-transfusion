#!/bin/sh
# Builds the site into dist/. Everything on the pages comes out of Blood code in src/.
set -eu
cd "$(dirname "$0")"
PATH="$HOME/.blood/bin:$PATH"; export PATH
BLOOD_WASM_LD="$PWD/bin/wasm-ld"; export BLOOD_WASM_LD

# Under the hood is drawn by the proxy's own filters, so take a fresh copy of them.
# Blood reads only a package's own regular files, which rules out a symlink.
mkdir -p src/compress
for f in ../src/compress/*.blood; do
  case "$f" in *_tests.blood) ;; *) cmp -s "$f" "src/compress/${f##*/}" || cp "$f" src/compress/ ;; esac
done

# The long file in the drawing is one of the proxy's own, wrapped as a Blood string.
{ printf 'namespace site.data\n\npub const LONG_FILE: str = r####"'; sed 's/ · /, /g' ../src/cache/bust.blood; printf '"####\n'; } > src/data/long_file.blood

rm -rf dist && mkdir -p dist
blood build site.main.main --release -o "$PWD/bin/site"
blood build . --release --emit cdylib --target wasm32-unknown-unknown -o "$PWD/dist/transfusion.wasm"
cp -r public/. dist/
bin/site build
find dist -type f -exec chmod 644 {} +
