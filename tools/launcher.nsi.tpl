; RawPrep setup + launcher (one exe) - with its own setup window, built by tools/build_exe.py
; Installed with this version: starts the app directly (no window from this exe; command line arguments,
; e.g. dropped files, are passed on). Else: a setup window that runs install.ps1 step by step (hidden) and
; shows its output and the progress. "/repair" forces the setup.

Unicode true
Target amd64-unicode
SetCompressor /SOLID lzma
RequestExecutionLevel user
ShowInstDetails show

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "TextFunc.nsh"

!define DISPLAYNAME "@DISPLAYNAME@"
!define DIRNAME "@DIRNAME@"
!define VERSION "@VERSION@"

Name "${DISPLAYNAME}"
OutFile "@OUTFILE@"
Caption "${DISPLAYNAME} - Setup"
BrandingText "tfrog  ·  ${DISPLAYNAME} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIFileVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${DISPLAYNAME}"
VIAddVersionKey "CompanyName" "tfrog"
VIAddVersionKey "FileDescription" "${DISPLAYNAME} (setup and launcher)"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "tfrog"
VIAddVersionKey "OriginalFilename" "@EXENAME@"

!define MUI_ICON "@ICON@"
!define MUI_WELCOMEFINISHPAGE_BITMAP "@SIDEBMP@"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "@HEADERBMP@"
!define MUI_ABORTWARNING
!define MUI_INSTFILESPAGE_COLORS "DDDDDD 141518"
!define MUI_INSTFILESPAGE_PROGRESSBAR "smooth"
!define MUI_PAGE_HEADER_TEXT "Installing ${DISPLAYNAME}"
!define MUI_PAGE_HEADER_SUBTEXT "@SUBTEXT@"
!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "${DISPLAYNAME} is ready"
!define MUI_INSTFILESPAGE_FINISHHEADER_SUBTEXT "It is on your desktop and in the Start menu."
!define MUI_INSTFILESPAGE_ABORTHEADER_TEXT "The setup did not finish"
!define MUI_INSTFILESPAGE_ABORTHEADER_SUBTEXT "See the last lines below - then start the setup again."
!insertmacro MUI_PAGE_INSTFILES

!define MUI_FINISHPAGE_TITLE "${DISPLAYNAME} is installed"
!define MUI_FINISHPAGE_TEXT "You find it on your desktop and in the Start menu.$\r$\n$\r$\nUpdates come from inside the app (Update app, bottom right)."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start ${DISPLAYNAME} now"
!define MUI_FINISHPAGE_RUN_FUNCTION StartApp
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_LANGUAGE "English"

Var AppDir
Var Params
Var Ver
Var Pyw
Var Script
Var PS

Function ReadLauncher
  ; -> $Pyw, $Script ("" if missing)
  StrCpy $Pyw ""
  StrCpy $Script ""
  ClearErrors
  FileOpen $0 "$AppDir\launcher.txt" r
  IfErrors done
  FileReadUTF16LE $0 $Pyw
  FileReadUTF16LE $0 $Script
  FileClose $0
  ${TrimNewLines} "$Pyw" $Pyw
  ${TrimNewLines} "$Script" $Script
done:
FunctionEnd

Function .onInit
  SetShellVarContext current
  StrCpy $AppDir "$LOCALAPPDATA\${DIRNAME}"
  ${GetParameters} $Params

  ; --- "/repair" -> always run the setup
  ClearErrors
  ${GetOptions} $Params "/repair" $R0
  IfErrors 0 setup

  ; --- installed with this version? -> just start the app, no window
  ClearErrors
  FileOpen $0 "$AppDir\version.txt" r
  IfErrors setup
  FileRead $0 $Ver
  FileClose $0
  ${TrimNewLines} "$Ver" $Ver
  StrCmp $Ver "${VERSION}" 0 setup
  Call ReadLauncher
  StrCmp $Pyw "" setup
  IfFileExists "$Pyw" 0 setup
  IfFileExists "$Script" 0 setup
  SetOutPath "$AppDir"
  Exec '"$Pyw" "$Script" $Params'
  Abort
setup:
FunctionEnd

!macro STEP NAME TEXT
  DetailPrint ""
  DetailPrint "${TEXT}"
  nsExec::ExecToLog '"$PS" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "$PLUGINSDIR\setup\install.ps1" -Gui -Step ${NAME}'
  Pop $0
  StrCmp $0 "0" +4
    DetailPrint "Setup stopped (step ${NAME}, code $0)."
    SetDetailsView show
    Abort "Setup stopped - see the lines above."
!macroend

Section "Setup"
  SetDetailsView show
  StrCpy $PS "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\setup"
@FILES@
@STEPS@
  SetOutPath "$TEMP"
  CreateDirectory "$AppDir"
  FileOpen $1 "$AppDir\version.txt" w
  FileWrite $1 "${VERSION}"
  FileClose $1
  DetailPrint ""
  DetailPrint "Done."
SectionEnd

Function StartApp
  Call ReadLauncher
  StrCmp $Pyw "" 0 +2
    Return
  SetOutPath "$AppDir"
  Exec '"$Pyw" "$Script"'
FunctionEnd
