r"""Build both LoopMedic release packages from this repo, with a privacy scan.

    python tools/pack-release.py [output folder]      (default: your Desktop)

Windows: LoopMedic\ + LoopMedic.zip  (source + build.ps1; setup compiles on the user's PC; CRLF text)
Linux:   LoopMedic-Linux\ + LoopMedic-Linux.tar.gz (LF only, scripts executable)

Needs, besides the repo:
  windows/lhm/                      LibreHardwareMonitorLib 0.9.6 DLLs (or set LOOPMEDIC_LHM to their folder)
  windows/package/pawnio/PawnIO_setup.exe   the official signed PawnIO installer (git-ignored)
Optional: tools/private-patterns.txt (git-ignored), one regex per line - extra words that must never
ship (your name, email, hardware). Generic checks for personal paths always run.
"""
import base64, hashlib, json, os, re, shutil, sys, tarfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN = os.path.join(ROOT, "windows")
LNX = os.path.join(ROOT, "linux")
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "Desktop")
LHM = os.environ.get("LOOPMEDIC_LHM") or os.path.join(WIN, "lhm")
PAWNIO = os.path.join(WIN, "package", "pawnio")
LICENSE = os.path.join(ROOT, "LICENSE.md")

PRIVATE = [rb"[A-Za-z]:\\+Users\\+", rb"/home/[A-Za-z]", rb"@gmail\.com"]
extra = os.path.join(ROOT, "tools", "private-patterns.txt")
if os.path.exists(extra):
    PRIVATE += [l.strip().encode() for l in open(extra, encoding="utf-8") if l.strip() and not l.startswith("#")]
else:
    print("note: tools/private-patterns.txt not found - only the generic privacy checks run")
problems = []


def scan(name, data):
    for pat in PRIVATE:
        if re.search(pat, data, re.I):
            problems.append(f"{name}: private text matching {pat.decode()}")


for need in (os.path.join(LHM, "LibreHardwareMonitorLib.dll"), os.path.join(PAWNIO, "PawnIO_setup.exe")):
    if not os.path.exists(need):
        sys.exit("missing: " + need)

# Third-party files that ship, pinned by SHA-256: a swapped or corrupted DLL / driver installer stops the build
# instead of going out inside a signed release. Updating LibreHardwareMonitorLib or PawnIO on purpose? Check the
# new files (PawnIO_setup.exe must carry namazso's valid signature), then put their new hashes here.
PINNED = {  # LibreHardwareMonitorLib 0.9.6 + its dependencies; HidSharp 2.6.4; PawnIO installer + license
    "lhm/BlackSharp.Core.dll": "cafb93afcc8d8a367e21f619673d05c06887d8964867fed1371f02ded1cd3e23",
    "lhm/DiskInfoToolkit.dll": "1acbf51b3c10c51c986cf43021680d34a2e38d9a5ba652bcfa9a1b5f7fc09800",
    "lhm/HidSharp.dll": "d86690efde30ea9179f669320f39148853793b743a98b531afeaf30598e22f54",
    "lhm/LibreHardwareMonitorLib.dll": "6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0",
    "lhm/Microsoft.Bcl.AsyncInterfaces.dll": "bda069b17261a50f36b3a79a88b0243d7b9f6508725598adf88d42471977720e",
    "lhm/Microsoft.Bcl.HashCode.dll": "3a4e851ee5fc0f6182aa5a3d65dc56fcd6979b65334b5c3b92fbdc791457c0ab",
    "lhm/RAMSPDToolkit-NDD.dll": "b6882354c7c8ec186617e421507743dbfae09c5c1fc24cef76a1d0c0c26651de",
    "lhm/System.Buffers.dll": "2d78d770c9cb997199154ae8c018b9f1d1efbc86729f7264dde6dbad2a12cac3",
    "lhm/System.CodeDom.dll": "e9bca8ecab5f02df389ee4b306c32a93d7822b524a6eca90e449e13d4b4283a3",
    "lhm/System.Collections.Immutable.dll": "8c0f09a8b1fd730da3f3d2c4c831cdd76e3fca6bc588523d8f7eacf16d5a24e9",
    "lhm/System.Formats.Nrbf.dll": "27514fbffb0776c37ede88ec371310844f7bec55a017627aad60180f268769e4",
    "lhm/System.IO.Pipelines.dll": "52a813c62932462d8f070f001acd1f264c0766a11a78c6d3c4f81ee3b1d67223",
    "lhm/System.Memory.dll": "d5e8e4866f9cfa66f7765660f84b210198893e55335487afe5ebda342c0e913d",
    "lhm/System.Numerics.Vectors.dll": "20c2fa81b8c70d651099d762954f285fd4f942e63b2d7217c145dab8d4b2f4c9",
    "lhm/System.Reflection.Metadata.dll": "6c1fe5d140f0f21fac0eea7b1d3e3bc2526c0027e857bcf5227af722a9b32a0d",
    "lhm/System.Resources.Extensions.dll": "c3748f17d2f5209cc795a88ad4946c12c3f6ef73b3015dc92c43f932a342b17c",
    "lhm/System.Runtime.CompilerServices.Unsafe.dll": "08cbd7278b66f1e68425a82d4b97181a4130d93e3dd91831407aba7212ccdacf",
    "lhm/System.Security.AccessControl.dll": "ff14c5f628b9a6798d173aefbba0a43d61e66f715108e2576ac0d3dfab9071d0",
    "lhm/System.Security.Principal.Windows.dll": "b4d8e15adc235d0e858e39b5133e5d00a4baa8c94f4f39e3b5e791b0f9c0c806",
    "lhm/System.Text.Encodings.Web.dll": "43e6dfb4aa333848be5066dcb3d490afc417d0f896aada2f17b5db5fcbb819fc",
    "lhm/System.Text.Json.dll": "7a7f2e0b942782739551b37546efc842f53c7fce3a8f0f56ad45a5cf78e2c214",
    "lhm/System.Threading.AccessControl.dll": "5e3a3902f04f840c0fc1f9c2f249f804f6cfdf7901b2e06778bc2a4603ae4694",
    "lhm/System.Threading.Tasks.Extensions.dll": "af4e13ef418fd89b432de20cd1dfb7fa10a7179c8dd049c9856316e50c5949ca",
    "pawnio/LICENSE.txt": "a9413befdb2ed33dda4aeaf29a9848467dcdcaf050847dc4a0f2fad3f803ebed",
    "pawnio/PawnIO_setup.exe": "1f519a22e47187f70a1379a48ca604981c4fcf694f4e65b734aaa74a9fba3032",
}


def check_pinned(rel, path):
    got = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if rel not in PINNED:
        problems.append(f"{rel}: not in the pinned list - check it, then add its SHA-256 ({got}) to PINNED")
    elif got != PINNED[rel]:
        problems.append(f"{rel}: SHA-256 {got} doesn't match the pinned {PINNED[rel]} - NOT a known-good file")

# ------------------------------------------------------------------ Windows
WIN_FILES = {  # release path: path in windows/
    "Install.bat": "package/Install.bat", "Uninstall.bat": "package/Uninstall.bat",
    "Watch-Pump.bat": "package/Watch-Pump.bat", "Watch-Pump.ps1": "package/Watch-Pump.ps1",
    "Setup-LoopMedic.ps1": "package/Setup-LoopMedic.ps1", "Setup-Gui.ps1": "package/Setup-Gui.ps1",
    "loopmedic.ico": "package/loopmedic.ico", "README.txt": "package/README.txt",
    "THIRD-PARTY-NOTICES.txt": "package/THIRD-PARTY-NOTICES.txt", "config.json": "package/config.template.json",
    "Install-LoopMedic.ps1": "Install-LoopMedic.ps1", "build.ps1": "build.ps1", "cpu-limits.json": "cpu-limits.json",
    "Update-LoopMedic.ps1": "package/Update-LoopMedic.ps1",
    "src/LoopMedic.cs": "src/LoopMedic.cs", "tray/LoopMedicTray.cs": "tray/LoopMedicTray.cs",
    "LICENSE.md": LICENSE, "CHANGELOG.md": "CHANGELOG.md",
    "licenses/MPL-2.0.txt": "package/licenses/MPL-2.0.txt", "licenses/Apache-2.0-HidSharp.txt": "package/licenses/Apache-2.0-HidSharp.txt",
    "licenses/MIT-dotnet.txt": "package/licenses/MIT-dotnet.txt",
}
# LibreHardwareMonitor's own window app needs these; LoopMedic only uses the library, so they don't ship
LHM_SKIP = {"aga.controls.dll", "oxyplot.dll", "oxyplot.windowsforms.dll", "microsoft.win32.taskscheduler.dll"}
if os.path.exists(os.path.join(WIN, "tray", "LoopMedic.ico")):
    WIN_FILES["tray/LoopMedic.ico"] = "tray/LoopMedic.ico"
wdst = os.path.join(OUT, "LoopMedic")
shutil.rmtree(wdst, ignore_errors=True)
for rel, src in WIN_FILES.items():
    data = open(os.path.join(WIN, src), "rb").read()
    scan(rel, data)
    if not rel.endswith(".ico"):
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")   # Windows line endings (cmd needs them for .bat)
    p = os.path.join(wdst, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(data)
shutil.copytree(PAWNIO, os.path.join(wdst, "pawnio"))
for f in os.listdir(PAWNIO):
    check_pinned("pawnio/" + f, os.path.join(PAWNIO, f))
os.makedirs(os.path.join(wdst, "lhm"))
for f in os.listdir(LHM):
    if f.lower().endswith(".dll") and f.lower() not in LHM_SKIP:
        check_pinned("lhm/" + f, os.path.join(LHM, f))
        shutil.copy2(os.path.join(LHM, f), os.path.join(wdst, "lhm", f))
shipped = {"pawnio/" + f for f in os.listdir(PAWNIO)} | {"lhm/" + f for f in os.listdir(LHM)}
for rel in PINNED:
    if rel not in shipped:
        problems.append(f"{rel}: pinned but missing from the package")
wzip = os.path.join(OUT, "LoopMedic.zip")
if os.path.exists(wzip):
    os.remove(wzip)
with zipfile.ZipFile(wzip, "w", zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(wdst):
        for f in files:
            full = os.path.join(root, f)
            z.write(full, "LoopMedic/" + os.path.relpath(full, wdst).replace("\\", "/"))

# ------------------------------------------------------------------ Linux
LNX_FILES = {f: f for f in ["install.sh", "uninstall.sh", "watch-fans.sh", "config.json", "README.txt", "CHANGELOG.md",
                            "loopmedic/loopmedic.py", "loopmedic/loopmedic_tray.py", "loopmedic/setup_loopmedic.py",
                            "loopmedic/setup_gui.py", "loopmedic/cpu-limits.json", "tests/run-tests.py"]}
LNX_FILES["LICENSE.md"] = LICENSE
EXEC = {"install.sh", "uninstall.sh", "watch-fans.sh", "loopmedic/loopmedic.py", "loopmedic/loopmedic_tray.py",
        "loopmedic/setup_loopmedic.py", "tests/run-tests.py"}
ldst = os.path.join(OUT, "LoopMedic-Linux")
shutil.rmtree(ldst, ignore_errors=True)
for rel, src in LNX_FILES.items():
    data = open(os.path.join(LNX, src), "rb").read().replace(b"\r\n", b"\n")
    scan("linux " + rel, data)
    p = os.path.join(ldst, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(data)
ltgz = os.path.join(OUT, "LoopMedic-Linux.tar.gz")
with tarfile.open(ltgz, "w:gz") as tar:
    for d in ("LoopMedic-Linux", "LoopMedic-Linux/loopmedic", "LoopMedic-Linux/tests"):
        ti = tarfile.TarInfo(d); ti.type = tarfile.DIRTYPE; ti.mode = 0o755
        tar.addfile(ti)
    for rel in LNX_FILES:
        p = os.path.join(ldst, rel)
        ti = tar.gettarinfo(p, arcname="LoopMedic-Linux/" + rel)
        ti.mode = 0o755 if rel in EXEC else 0o644
        ti.uid = ti.gid = 1000; ti.uname = ti.gname = "user"
        with open(p, "rb") as fh:
            tar.addfile(ti, fh)

# ------------------------------------------------------------------ signatures (for the trays' update check)
# RSA PKCS#1 v1.5 over SHA-256, base64 in <package>.sig. The private key lives OUTSIDE the repo; the trays
# carry the public half and refuse an update whose signature doesn't check out.
KEY = os.environ.get("LOOPMEDIC_SIGNING_KEY") or os.path.join(os.path.expanduser("~"), "Documents", "LoopMedic-signing", "release-key.json")
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def pkcs1(data, k):
    di = SHA256_PREFIX + hashlib.sha256(data).digest()
    return b"\x00\x01" + b"\xff" * (k - len(di) - 3) + b"\x00" + di


if problems:   # a pinned-file mismatch or private text: never sign what failed a check
    problems.append("packages NOT signed because of the problems above")
elif os.path.exists(KEY):
    key = json.load(open(KEY, encoding="utf-8"))
    n, e, d = (int(key[x], 16) for x in ("n", "e", "d"))
    k = (n.bit_length() + 7) // 8
    fp = hashlib.sha256(n.to_bytes(k, "big")).hexdigest().upper()
    print("signing with key", " ".join(fp[i:i + 4] for i in range(0, 64, 4)), "- must be one of the fingerprints in README.md")
    for pkg in (wzip, ltgz):
        data = open(pkg, "rb").read()
        sig = pow(int.from_bytes(pkcs1(data, k), "big"), d, n).to_bytes(k, "big")
        if pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big") != pkcs1(data, k):   # check our own work
            problems.append(f"{pkg}: signature didn't verify")
        open(pkg + ".sig", "w").write(base64.b64encode(sig).decode() + "\n")
        print("signed", os.path.basename(pkg))
else:
    problems.append("signing key not found (" + KEY + ") - packages are NOT signed; the trays' updater will refuse them")

print("Windows zip:", os.path.getsize(wzip), "bytes,", len(zipfile.ZipFile(wzip).namelist()), "files")
print("Linux tar.gz:", os.path.getsize(ltgz), "bytes")
print("problems:", problems or "none")
sys.exit(1 if problems else 0)
