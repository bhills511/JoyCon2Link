$ErrorActionPreference = 'Stop'
$py="$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"
@"
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
root=Path('dist-0.2.2/JoyCon2Link')
out=Path('package/payload-0.2.2.zip')
assert (root / 'JoyCon2Link.exe').is_file()
with ZipFile(out, 'w', ZIP_DEFLATED, compresslevel=6) as z:
    for p in sorted(root.rglob('*')):
        if p.is_file():
            z.write(p,p.relative_to(root).as_posix())
    for name in ('README.md', 'LICENSE', 'NOTICE'):
        z.write(name)
with ZipFile(out) as z:
    assert z.testzip() is None
    assert z.read('_internal/patches/Lichii-JoyCon2Link-Direct.patch') == Path('patches/Lichii-JoyCon2Link-Direct.patch').read_bytes()
    assert z.read('_internal/joycon2link.toml') == Path('joycon2link.toml').read_bytes()
    print(f'Verified {len(z.namelist())} files.')
"@ | & $py -
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}
$out='package\JoyCon2Link-Setup-0.2.2-Final-Windows-x64.exe'
& 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe' /nologo /target:winexe /platform:x64 /optimize+ "/out:$out" /reference:System.Windows.Forms.dll /reference:System.IO.Compression.dll /reference:Microsoft.CSharp.dll /resource:package\payload-0.2.2.zip,payload.zip package\Setup.0.2.2.cs
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}
$verify=Start-Process -FilePath (Resolve-Path $out).Path -ArgumentList '--verify' -WindowStyle Hidden -PassThru -Wait
if($verify.ExitCode -ne 0){throw "Installer verification failed: $($verify.ExitCode)"}
Move-Item -LiteralPath $out -Destination 'package\JoyCon2Link-Setup-0.2.2-Windows-x64.exe' -Force
Get-FileHash 'package\JoyCon2Link-Setup-0.2.2-Windows-x64.exe' -Algorithm SHA256 | Select-Object -ExpandProperty Hash

