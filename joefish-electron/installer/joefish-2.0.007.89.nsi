Unicode True
!include "MUI2.nsh"

!define APP_NAME "JoeFish 2.0"
!ifndef APP_VERSION
!define APP_VERSION "2.0.007.89"
!endif
!define APP_PUBLISHER "JoeFish Systems"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\JoeFish-2.0"
!define APP_REG_KEY "Software\JoeFish 2.0"
!define SRC_DIR "..\out\win-unpacked"
!define ICON_FILE "..\tools\bin\joefish-original-1.ico"

Name "${APP_NAME}"
OutFile "..\release\JoeFish-2.0.007.89-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\JoeFish 2.0"
RequestExecutionLevel user
SetCompressor /SOLID lzma

Icon "${ICON_FILE}"
UninstallIcon "${ICON_FILE}"

VIProductVersion "2.0.7.89"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "FileDescription" "${APP_NAME} Setup"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey "LegalCopyright" "Copyright (c) 2026 ${APP_PUBLISHER}"

!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "German"
!insertmacro MUI_LANGUAGE "French"
!insertmacro MUI_LANGUAGE "Spanish"

!macro CheckNotRunning
  InitPluginsDir
  FileOpen $0 "$PLUGINSDIR\check-running.ps1" w
  FileWrite $0 'param([string]$$installDir)$\n'
  FileWrite $0 '$$full = [System.IO.Path]::GetFullPath($$installDir) + [System.IO.Path]::DirectorySeparatorChar$\n'
  FileWrite $0 '$$procs = Get-CimInstance Win32_Process | Where-Object { $$_.ExecutablePath }$\n'
  FileWrite $0 'foreach ($$p in $$procs) { try { $$fp = [System.IO.Path]::GetFullPath($$p.ExecutablePath); if ($$fp.StartsWith($$full, [System.StringComparison]::OrdinalIgnoreCase)) { exit 11 } } catch {} }$\n'
  FileWrite $0 'exit 0$\n'
  FileClose $0
  nsExec::ExecToStack 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\check-running.ps1" "$INSTDIR"'
  Pop $0
  Pop $1
!macroend

Function .onInit
  SetShellVarContext current
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\JoeFish 2.0"
  !insertmacro CheckNotRunning
  StrCmp $0 "0" check_ok
  MessageBox MB_OK|MB_ICONSTOP "JoeFish 2.0 is running from $INSTDIR or its process state could not be verified.$\n$\nPlease close JoeFish 2.0 before running this installer. No processes were closed automatically." /SD IDOK
  SetErrorLevel 2
  Abort
  check_ok:
FunctionEnd

Section "Install"
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  ; Staged rollback: keep the previous EXE until the new build launches once.
  IfFileExists "$INSTDIR\JoeFish.exe" 0 rollback_done
  Delete "$INSTDIR\JoeFish-prev.exe"
  Rename "$INSTDIR\JoeFish.exe" "$INSTDIR\JoeFish-prev.exe"
  rollback_done:
  File /r "${SRC_DIR}\*.*"
  ; Clean up the single-file engine from early 2.0.7 builds; 2.0.7+ ships the
  ; faster, single-process onedir engine under resources\bin\engine\.
  Delete "$INSTDIR\resources\bin\joefish-engine.exe"
  Delete "$INSTDIR\debug.log"

  Delete "$INSTDIR\Uninstall JoeFish 2.0.exe"
  WriteUninstaller "$INSTDIR\Uninstall JoeFish 2.0.exe"

  CreateDirectory "$SMPROGRAMS\JoeFish 2.0"
  CreateShortcut "$SMPROGRAMS\JoeFish 2.0\JoeFish 2.0.lnk" "$INSTDIR\JoeFish.exe" "" "$INSTDIR\JoeFish.exe" 0
  CreateShortcut "$SMPROGRAMS\JoeFish 2.0\Uninstall JoeFish 2.0.lnk" "$INSTDIR\Uninstall JoeFish 2.0.exe" "" "$INSTDIR\Uninstall JoeFish 2.0.exe" 0
  CreateShortcut "$DESKTOP\JoeFish 2.0.lnk" "$INSTDIR\JoeFish.exe" "" "$INSTDIR\JoeFish.exe" 0

  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\JoeFish.exe,0"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall JoeFish 2.0.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall JoeFish 2.0.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" 405000

  WriteRegStr HKCU "${APP_REG_KEY}" "InstallDir" "$INSTDIR"
SectionEnd

Function un.onInit
  SetShellVarContext current
  !insertmacro CheckNotRunning
  StrCmp $0 "0" un_check_ok
  MessageBox MB_OK|MB_ICONSTOP "JoeFish 2.0 is running from $INSTDIR or its process state could not be verified.$\n$\nPlease close JoeFish 2.0 before uninstalling. No processes were closed automatically." /SD IDOK
  SetErrorLevel 2
  Abort
  un_check_ok:
FunctionEnd

Section "Uninstall"
  SetShellVarContext current

  Delete "$INSTDIR\chrome_100_percent.pak"
  Delete "$INSTDIR\chrome_200_percent.pak"
  Delete "$INSTDIR\d3dcompiler_47.dll"
  Delete "$INSTDIR\dxcompiler.dll"
  Delete "$INSTDIR\electron_wer.dll"
  Delete "$INSTDIR\ffmpeg.dll"
  Delete "$INSTDIR\icudtl.dat"
  Delete "$INSTDIR\JoeFish.exe"
  Delete "$INSTDIR\JoeFish-prev.exe"
  Delete "$INSTDIR\LICENSE.electron.txt"
  Delete "$INSTDIR\LICENSES.chromium.html"
  Delete "$INSTDIR\resources.pak"
  Delete "$INSTDIR\snapshot_blob.bin"
  Delete "$INSTDIR\v8_context_snapshot.bin"
  Delete "$INSTDIR\version"
  Delete "$INSTDIR\vk_swiftshader_icd.json"
  Delete "$INSTDIR\vk_swiftshader.dll"
  Delete "$INSTDIR\vulkan-1.dll"

  Delete "$INSTDIR\locales\*.pak"
  RMDir "$INSTDIR\locales"

  Delete "$INSTDIR\debug.log"

  Delete "$INSTDIR\resources\app.asar"
  Delete "$INSTDIR\resources\default_app.asar"
  Delete "$INSTDIR\resources\bin\joefish-win32-bridge.exe"
  Delete "$INSTDIR\resources\bin\joefish-engine.exe"
  Delete "$INSTDIR\resources\bin\run.exe"
  ; Scoped recursive removal of OUR onedir engine folder only (never $INSTDIR itself).
  RMDir /r "$INSTDIR\resources\bin\engine"
  RMDir "$INSTDIR\resources\bin"
  RMDir "$INSTDIR\resources"

  Delete "$DESKTOP\JoeFish 2.0.lnk"
  Delete "$SMPROGRAMS\JoeFish 2.0\JoeFish 2.0.lnk"
  Delete "$SMPROGRAMS\JoeFish 2.0\Uninstall JoeFish 2.0.lnk"
  RMDir "$SMPROGRAMS\JoeFish 2.0"

  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "${APP_REG_KEY}"

  ; Never touch Uninstall JoeFish 2.1 Sovereign.exe or any 2.1 Sovereign / JoeFi$h shortcuts.

  ; Opt-in only: JOEFISH_REMOVE_USERDATA=1 also removes JoeFish 2.0 userData
  ; (%APPDATA%\joefish-desktop: settings, engine patterns/logs). Default keeps it.
  ReadEnvStr $R0 "JOEFISH_REMOVE_USERDATA"
  StrCmp $R0 "1" remove_userdata skip_userdata
  remove_userdata:
  RMDir /r "$APPDATA\joefish-desktop"
  skip_userdata:

  RMDir "$INSTDIR"
  Exec 'cmd.exe /C ping 127.0.0.1 -n 3 >NUL & del /F /Q "$INSTDIR\Uninstall JoeFish 2.0.exe"'
SectionEnd


