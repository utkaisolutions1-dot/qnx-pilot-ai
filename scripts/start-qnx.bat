@echo off
setlocal

REM Resolve QNX 8.0 QEMU VM directory dynamically (override with QNX_VM_DIR env var)
if not defined QNX_VM_DIR (
    if exist "%USERPROFILE%\qnx_vm" (
        set "QNX_VM_DIR=%USERPROFILE%\qnx_vm"
    ) else if exist "C:\qnx_vm" (
        set "QNX_VM_DIR=C:\qnx_vm"
    ) else (
        set "QNX_VM_DIR=%USERPROFILE%\qnx_vm"
    )
)

if not exist "%QNX_VM_DIR%\output\disk-qemu.vmdk" (
    echo [ERROR] QNX 8.0 disk image not found at "%QNX_VM_DIR%\output\disk-qemu.vmdk"
    echo Set QNX_VM_DIR to your QNX 8.0 QEMU VM directory and try again.
    pause
    exit /b 1
)

if not exist "%QNX_VM_DIR%\output\ifs.bin" (
    echo [ERROR] QNX 8.0 kernel image not found at "%QNX_VM_DIR%\output\ifs.bin"
    pause
    exit /b 1
)

REM Auto-detect qemu-system-x86_64.exe from standard locations or system PATH
set "QEMU_BIN="
if exist "%ProgramFiles%\qemu\qemu-system-x86_64.exe" (
    set "QEMU_BIN=%ProgramFiles%\qemu\qemu-system-x86_64.exe"
) else if exist "C:\msys64\ucrt64\bin\qemu-system-x86_64.exe" (
    set "QEMU_BIN=C:\msys64\ucrt64\bin\qemu-system-x86_64.exe"
) else if exist "%USERPROFILE%\qnx800\host\win64\x86_64\usr\bin\qemu-system-x86_64.exe" (
    set "QEMU_BIN=%USERPROFILE%\qnx800\host\win64\x86_64\usr\bin\qemu-system-x86_64.exe"
) else (
    for /f "delims=" %%I in ('where qemu-system-x86_64.exe 2^>nul') do (
        if not defined QEMU_BIN set "QEMU_BIN=%%I"
    )
)

if not defined QEMU_BIN (
    echo [ERROR] qemu-system-x86_64.exe was not found.
    echo Checked:
    echo   - %ProgramFiles%\qemu
    echo   - C:\msys64\ucrt64\bin
    echo   - %USERPROFILE%\qnx800\host\win64\x86_64\usr\bin
    echo   - System PATH
    echo Install QEMU for Windows or add qemu-system-x86_64.exe to PATH, then retry.
    pause
    exit /b 1
)

echo ============================================================
echo   Starting QNX Neutrino 8.0 QEMU VM
echo   VM Dir : %QNX_VM_DIR%
echo   QEMU   : %QEMU_BIN%
echo   SSH    : localhost:2222 -^> guest:22
echo   HTTP   : localhost:8080 -^> guest:8080
echo ============================================================

cd /d "%QNX_VM_DIR%"
"%QEMU_BIN%" -smp 2 -cpu max -m 1G -drive file=output/disk-qemu.vmdk,if=ide,id=drv0 -kernel output/ifs.bin -nographic -serial mon:stdio -netdev user,id=net0,hostfwd=tcp::2222-:22,hostfwd=tcp::8080-:8080 -device virtio-net-pci,netdev=net0

endlocal
