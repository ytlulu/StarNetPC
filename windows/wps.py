"""
Sambung ke HP sumber lewat WiFi Direct (WPS/pairing) dari Windows. EKSPERIMENTAL.

Windows tidak membuka WPS ke aplikasi biasa, jadi dipakai API WinRT `Windows.Devices.WiFiDirect`
lewat PowerShell (bawaan Windows, tanpa paket tambahan). Koneksi WiFi Direct hanya hidup selama
objek WiFiDirectDevice hidup, jadi proses PowerShell dibiarkan berjalan sampai disconnect().

Bila perangkat WiFi PC tidak mendukung WiFi Direct atau API gagal, fungsi mengembalikan None dan
pesan galat asli dari Windows ditulis ke log supaya mudah dilacak.
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

IS_WIN = sys.platform.startswith("win")
NOWIN = 0x08000000 if IS_WIN else 0

_proc = None
_lock = threading.Lock()

SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$hint = $args[0]
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType=WindowsRuntime]
  $null = [Windows.Devices.Enumeration.DevicePairingResult, Windows.Devices.Enumeration, ContentType=WindowsRuntime]
  $null = [Windows.Devices.WiFiDirect.WiFiDirectDevice, Windows.Devices.WiFiDirect, ContentType=WindowsRuntime]
  $null = [Windows.Devices.WiFiDirect.WiFiDirectConnectionParameters, Windows.Devices.WiFiDirect, ContentType=WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
      $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
      $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Await($op, [Type]$t) {
    $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op))
    if (-not $task.Wait(60000)) { throw 'waktu habis' }
    return $task.Result
  }

  $sel = [Windows.Devices.WiFiDirect.WiFiDirectDevice]::GetDeviceSelector(
           [Windows.Devices.WiFiDirect.WiFiDirectDeviceSelectorType]::AssociationEndpoint)
  $devs = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($sel)) `
                ([Windows.Devices.Enumeration.DeviceInformationCollection])
  if ($devs.Count -eq 0) {
    Write-Output 'ERR:Tidak ada perangkat WiFi Direct terdeteksi. Pastikan HP sumber sudah MULAI BAGIKAN dan WiFi PC menyala.'
    exit 2
  }
  $names = @(); foreach ($d in $devs) { $names += $d.Name }
  Write-Output ('INFO:Perangkat WiFi Direct terlihat: ' + ($names -join ', '))
  $pick = $null
  if ($hint) { foreach ($d in $devs) { if ($d.Name -like ('*' + $hint + '*')) { $pick = $d; break } } }
  if (-not $pick) { $pick = $devs[0] }
  Write-Output ('INFO:Menyambung ke ' + $pick.Name + ' ...')

  if (-not $pick.Pairing.IsPaired) {
    try {
      $null = Await ($pick.Pairing.PairAsync()) ([Windows.Devices.Enumeration.DevicePairingResult])
    } catch { Write-Output ('INFO:Pairing: ' + $_.Exception.Message) }
  }
  $cp = New-Object Windows.Devices.WiFiDirect.WiFiDirectConnectionParameters
  $cp.GroupOwnerIntent = 0
  $dev = Await ([Windows.Devices.WiFiDirect.WiFiDirectDevice]::FromIdAsync($pick.Id, $cp)) `
               ([Windows.Devices.WiFiDirect.WiFiDirectDevice])
  $pairs = $dev.GetConnectionEndpointPairs()
  if ($pairs.Count -eq 0) { Write-Output 'ERR:Tersambung tetapi alamat HP tidak diketahui.'; exit 3 }
  Write-Output ('HOST:' + $pairs[0].RemoteHostName.RawName)
  # tahan koneksi tetap hidup sampai Python menutup stdin
  $null = [Console]::In.ReadToEnd()
  $dev.Dispose()
} catch {
  Write-Output ('ERR:' + $_.Exception.Message)
  exit 1
}
'''


def available():
    return IS_WIN


def connect(log, hint="", timeout=75):
    """Return host HP sumber (mis. 192.168.49.1) atau None. Proses dibiarkan hidup sampai disconnect()."""
    global _proc
    if not IS_WIN:
        log("WPS hanya tersedia di Windows.")
        return None
    disconnect()
    path = os.path.join(tempfile.gettempdir(), "stardevnett_wps.ps1")
    try:
        with open(path, "w", encoding="utf-8-sig") as f:   # BOM supaya PowerShell 5.1 baca UTF-8
            f.write(SCRIPT)
        p = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path, hint or ""],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
    except Exception as e:
        log("WPS gagal dijalankan: %s" % e)
        return None
    with _lock:
        _proc = p
    result = {"host": None, "err": None}

    def reader():
        try:
            for ln in p.stdout:
                ln = ln.strip()
                if ln.startswith("HOST:"):
                    result["host"] = ln[5:].strip()
                elif ln.startswith("ERR:"):
                    result["err"] = ln[4:].strip()
                elif ln.startswith("INFO:"):
                    log(ln[5:].strip())
        except Exception:
            pass

    threading.Thread(target=reader, daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < timeout and result["host"] is None and result["err"] is None and p.poll() is None:
        time.sleep(0.3)
    if result["host"]:
        log("WPS tersambung. HP sumber: %s" % result["host"])
        return result["host"]
    disconnect()
    log("WPS gagal: %s" % (result["err"] or "tidak ada respons dari Windows (WiFi Direct tidak didukung?)"))
    return None


def disconnect():
    global _proc
    with _lock:
        p, _proc = _proc, None
    if p is None:
        return
    try:
        if p.stdin:
            p.stdin.close()
    except Exception:
        pass
    try:
        p.wait(timeout=3)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
