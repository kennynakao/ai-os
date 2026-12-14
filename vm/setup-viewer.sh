#!/bin/sh
# Creates a local noVNC bundle. Only the first installation needs a download.
set -eu
umask 077
cd "$(dirname "$0")/.."
mkdir -p .runtime/remote
cd .runtime/remote
python3 - <<'PY'
import base64
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import tarfile
import urllib.request

version = "1.6.0"
# Integrity pinned to the SHA512 in npm's @novnc/novnc 1.6.0 metadata.
expected = base64.b64decode(
    "CJrmdSe9Yt2ZbLsJpVFoVkEu0KICEvnr3njW25Nz0jodaiFJtg8AYLGZogRYy0/N5HUWkGUsCmegKXYBSqwygw=="
)
archive = Path("novnc-" + version + ".tgz")
sha = expected.hex()
cached = Path("npmcache/_cacache/content-v2/sha512") / sha[:2] / sha[2:4] / sha[4:]
if archive.is_file():
    binary = archive.read_bytes()
elif cached.is_file():
    binary = cached.read_bytes()
else:
    url = "https://registry.npmjs.org/@novnc/novnc/-/" + archive.name
    with urllib.request.urlopen(url, timeout=60) as response:
        binary = response.read()
if hashlib.sha512(binary).digest() != expected:
    raise SystemExit("noVNC failed verification. No scripts were loaded.")
if not archive.is_file():
    archive.write_bytes(binary)

# This pinned release is CommonJS, contains no external runtime dependencies
# and uses only literal relative imports. Link modules without eval or npm hooks.
modules = {}
with tarfile.open(fileobj=io.BytesIO(binary), mode="r:gz") as tar:
    for item in tar:
        if not item.isfile():
            continue
        if item.name in ("package/LICENSE.txt", "package/AUTHORS"):
            Path("novnc-" + Path(item.name).name).write_bytes(tar.extractfile(item).read())
        if item.name.startswith("package/lib/") and item.name.endswith(".js"):
            modules[item.name[8:]] = tar.extractfile(item).read().decode("utf-8")
parts = ["""/*! noVNC 1.6.0, MPL-2.0. See novnc-LICENSE.txt and novnc-AUTHORS.
Source: https://github.com/novnc/noVNC/tree/v1.6.0 */
window.RFBReady = (async function () {
const modules = Object.create(null);
const loaded = Object.create(null);
function load(name) {
  if (!loaded[name]) {
    const mod = loaded[name] = {exports:{}};
    modules[name](mod, mod.exports, load);
  }
  return loaded[name].exports;
}
"""]
for name in sorted(modules):
    def resolve(match):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(name), match.group(1)))
        if target not in modules:
            raise ValueError("Missing noVNC module " + target)
        return "require(" + json.dumps(target) + ")"
    js = re.sub(r'require\("([^"]+)"\)', resolve, modules[name])
    # This release probes WebCodecs with top-level await in the browser module.
    prefix = "async " if name == "lib/util/browser.js" else ""
    parts.append("modules[" + json.dumps(name) + "] = " + prefix + "function(module,exports,require){\n" + js + "\n};")
parts.append("""const browser = loaded["lib/util/browser.js"] = {exports:{}};
await modules["lib/util/browser.js"](browser, browser.exports, load);
return load("lib/rfb.js").default;
})();""")
temp = Path("novnc.tmp")
temp.write_text("\n".join(parts), encoding="utf-8")
temp.replace("novnc.js")
print("Verified and linked noVNC " + version + " for local use.")
PY
