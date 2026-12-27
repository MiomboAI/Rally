"""Reproduce the bundled browser terminal from a pinned npm archive without installing it."""
import base64
import hashlib
import io
from pathlib import Path
import tarfile
import urllib.request

VERSION = "0.4.0-next.20.g1858a59"
INTEGRITY = "NXA9H3IJlx+DGJukXbOPQWFkigYdAatTqkoIvM8tvhfbaYoDf3gGKxXLLyXtLYOBt5qzGdEZa294TU36gULjVg=="
VENDOR = Path(__file__).parent / "dispatcher/web/vendor"


def build(blob):
    if base64.b64encode(hashlib.sha512(blob).digest()).decode() != INTEGRITY:
        raise ValueError("unexpected package digest")
    with tarfile.open(fileobj=io.BytesIO(blob)) as package:
        js = package.extractfile("package/dist/ghostty-web.js").read().decode()
        wasm = package.extractfile("package/dist/ghostty-vt.wasm").read()
        license_text = package.extractfile("package/LICENSE").read()

    def patch(old, new):
        nonlocal js
        if js.count(old) != 1:
            raise ValueError("unexpected vendor source")
        js = js.replace(old, new)

    # Keep the module and parser same-origin, including under a strict CSP.
    patch("data:application/wasm;base64," + base64.b64encode(wasm).decode(), "/ghostty-vt.wasm")
    # Browser build. Omit the Node filesystem fallback and parser debug logs.
    patch(js[js.index('    if (typeof Bun'):js.index('    if (!Q) {\n      const C = await fetch(A);')], '')
    patch(js[js.index('        log: (C, I) => {'):js.index('\n      }\n    });\n    return new q(E);')],
          '        log: () => {}')
    # FitAddon reserves IA pixels for the scrollbar. Give the renderer that
    # space so clearing the track never erases the two rightmost columns.
    # Compare integer canvas sizes even at fractional browser zoom.
    patch('resize(A, Q) {\n    const g = A * this.metrics.width, E = Q * this.metrics.height;',
          'resize(A, Q) {\n    const g = A * this.metrics.width + IA, E = Q * this.metrics.height;')
    patch('this.canvas.width !== D.cols * this.metrics.width * this.devicePixelRatio',
          'this.canvas.width !== Math.floor((D.cols * this.metrics.width + IA) * this.devicePixelRatio)')
    patch('this.canvas.height !== D.rows * this.metrics.height * this.devicePixelRatio',
          'this.canvas.height !== Math.floor(D.rows * this.metrics.height * this.devicePixelRatio)')
    # No navigation from untrusted pane text, including application links.
    patch('window.open(h, "_blank", "noopener,noreferrer")', 'void 0')
    patch('window.open(D, "_blank", "noopener,noreferrer")', 'void 0')
    # The upstream build sets isOpen false before cleanup and leaves an
    # anonymous listener on document. Release both when the dialog closes.
    patch('this.isOpen && typeof document < "u" && document.removeEventListener("mouseup"',
          'typeof document < "u" && document.removeEventListener("mouseup"')
    patch('document.addEventListener("mousedown", (Q) => {',
          'document.addEventListener("mousedown", this.documentDown = (Q) => {')
    patch('this.selectionChangedEmitter.dispose(), this.stopAutoScroll()',
          'document.removeEventListener("mousedown", this.documentDown), this.selectionChangedEmitter.dispose(), this.stopAutoScroll()')
    VENDOR.mkdir(exist_ok=True)
    (VENDOR / "ghostty-web.js").write_text(f"// ghostty-web {VERSION} · MIT · see ghostty-LICENSE and tools/vendor_ghostty.py\n" + js)
    (VENDOR / "ghostty-vt.wasm.b64").write_bytes(base64.encodebytes(wasm))
    (VENDOR / "ghostty-LICENSE").write_bytes(license_text)


if __name__ == "__main__":
    with urllib.request.urlopen(f"https://registry.npmjs.org/ghostty-web/-/ghostty-web-{VERSION}.tgz", timeout=20) as response:
        build(response.read())
