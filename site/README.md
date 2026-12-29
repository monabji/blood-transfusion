# Blood Transfusion website

Six pages written in Blood. `src/page` and `src/view` produce the HTML, `src/style` produces the CSS, and the few buttons run as WebAssembly built from the same code. The charts are drawn at build time. The drawing on Under the hood is made by the filters from `../src/compress`.

A browser can't start WebAssembly or touch the page without JavaScript, so there is one small script in `src/web/bridge.blood`. The star button on Home has its own, `src/web/splatter.blood`, which draws the blood with WebGL and loads only when someone goes for the button.

## Run it

```sh
sh build.sh       # writes dist/
bin/site serve    # http://127.0.0.1:4321
```

`dist/` is a plain static site and can be hosted anywhere.

The WebAssembly step needs `wasm-ld` from LLD 23, on your PATH or unpacked into `.tools/lld`.

## Where things are

| To change | Edit |
| --- | --- |
| Install commands | `src/data/install.blood` (curl, Node, Homebrew, WSL) |
| Benchmark figures | `src/data/bench.blood`, taken from `../BENCHMARKS.md` |
| Questions and answers | `src/data/faq.blood` |
| Charts | `src/view/charts.blood`, with every number in `src/data/bench.blood` |
| Pictures and film | `public/media/`, made by `art/render.sh` and `art/media.sh` |
| Share image | `public/og.png`, a 1200 by 630 picture of the home page |
