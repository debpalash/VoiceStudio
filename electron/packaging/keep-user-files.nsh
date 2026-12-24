; Updating or uninstalling deletes the whole install folder. People choose folders
; inside it for voices, projects and models, and lost them all (#4962).
;
; Everything there that is not part of the app is moved to a folder beside it
; before the deletion and straight back afterwards. Renames on one drive take no
; time or space, whatever the size. If a file cannot be moved, nothing is deleted.
;
; An update runs the OLD version's uninstaller, so the new installer does this
; around it (patches/app-builder-lib). Our own uninstaller does it for itself.
!include LogicLib.nsh

!define KEEP_SUFFIX ".voicestudio-keep"
!define KEEP_MAX 99
; One value per folder whose files are aside, named after that folder. The old
; uninstaller removes the app's own entry, so without this a retry after a cut-off
; update could not find them.
!define KEEP_RECORD "Software\${APP_GUID}-kept-files"

Var keepFrom      ; folder about to be deleted
Var keepAside     ; where its user files wait
Var keepFailed    ; an entry that could not be moved, or ""
Var keepName
Var keepFind
Var keepTry
Var keepLeft      ; 1 when some files could not be moved back
; 1 in an uninstaller run by an update: setup holds the current files aside at that
; moment, and putting an older leftover back would take their place.
Var keepOwnOnly
Var keepErrors    ; the caller's error flag, which uninstall results travel in

; Sets $R9 to 1 when $keepName is one of the app's own files, else 0. Everything
; not named here counts as the user's. windows-installer-user-files.test.mjs checks
; this list against the Electron version that is packaged.
!macro keepOwn NAME
  ${If} $keepName == "${NAME}"
    StrCpy $R9 1
  ${EndIf}
!macroend

!macro keepIsOurs
  StrCpy $R9 0
  !insertmacro keepOwn "${PRODUCT_FILENAME}.exe"
  !insertmacro keepOwn "Uninstall ${PRODUCT_FILENAME}.exe"
  !insertmacro keepOwn "uninstallerIcon.ico"
  !insertmacro keepOwn "locales"
  !insertmacro keepOwn "resources"
  !insertmacro keepOwn "chrome_100_percent.pak"
  !insertmacro keepOwn "chrome_200_percent.pak"
  !insertmacro keepOwn "d3dcompiler_47.dll"
  !insertmacro keepOwn "dxcompiler.dll"
  !insertmacro keepOwn "dxil.dll"
  !insertmacro keepOwn "ffmpeg.dll"
  !insertmacro keepOwn "icudtl.dat"
  !insertmacro keepOwn "libEGL.dll"
  !insertmacro keepOwn "libGLESv2.dll"
  !insertmacro keepOwn "LICENSE.electron.txt"
  !insertmacro keepOwn "LICENSES.chromium.html"
  !insertmacro keepOwn "resources.pak"
  !insertmacro keepOwn "snapshot_blob.bin"
  !insertmacro keepOwn "v8_context_snapshot.bin"
  !insertmacro keepOwn "vk_swiftshader.dll"
  !insertmacro keepOwn "vk_swiftshader_icd.json"
  !insertmacro keepOwn "vulkan-1.dll"
!macroend

; Moves $R7\$keepName to $R6. An antivirus scan can hold a file for a moment.
!macro keepMove
  StrCpy $keepTry 0
  ${Do}
    ClearErrors
    Rename "$R7\$keepName" "$R6\$keepName"
    ${IfNot} ${Errors}
      ${ExitDo}
    ${EndIf}
    IntOp $keepTry $keepTry + 1
    ${If} $keepTry >= 10
      StrCpy $keepFailed "$R7\$keepName"
      ${ExitDo}
    ${EndIf}
    Sleep 500
  ${Loop}
!macroend

!macro keepFunctions UN
  ; Moves everything in $R7 back into $keepFrom. Never replaces what is there.
  Function ${UN}keepRestoreFolder
    ${If} ${FileExists} "$R7\*.*"
      CreateDirectory "$keepFrom"
      StrCpy $R6 "$keepFrom"
      FindFirst $keepFind $keepName "$R7\*.*"
      ${DoWhile} $keepName != ""
        ${If} $keepName != "."
        ${AndIf} $keepName != ".."
        ${AndIfNot} ${FileExists} "$keepFrom\$keepName"
          !insertmacro keepMove
        ${EndIf}
        FindNext $keepFind $keepName
      ${Loop}
      FindClose $keepFind
      ; Fails while something is left in it, which is what we want.
      RMDir "$R7"
      ${If} ${FileExists} "$R7\*.*"
        StrCpy $keepLeft 1
        MessageBox MB_OK|MB_ICONEXCLAMATION "Some of your files could not be moved back to $keepFrom. They are safe in $R7." /SD IDOK
      ${EndIf}
    ${EndIf}
  FunctionEnd

  Function ${UN}keepUserFilesBack
    StrCpy $keepErrors 0
    ${If} ${Errors}
      StrCpy $keepErrors 1
    ${EndIf}
    Push $R0
    Push $R6
    Push $R7
    StrCpy $keepLeft 0
    ${If} $keepFrom != ""
      ${If} $keepOwnOnly == 1
        ${If} $keepAside != ""
          StrCpy $R7 "$keepAside"
          Call ${UN}keepRestoreFolder
        ${EndIf}
      ${Else}
        ; Newest first, so that a leftover of an update that was cut off, for example
        ; by a power cut, never takes the place of newer files.
        StrCpy $R0 ${KEEP_MAX}
        ${While} $R0 >= 0
          StrCpy $R7 "$keepFrom${KEEP_SUFFIX}$R0"
          Call ${UN}keepRestoreFolder
          IntOp $R0 $R0 - 1
        ${EndWhile}
        ${If} $keepLeft == 0
        ${AndIf} ${FileExists} "$keepFrom\*.*"
          DeleteRegValue SHELL_CONTEXT "${KEEP_RECORD}" "$keepFrom"
          EnumRegValue $R6 SHELL_CONTEXT "${KEEP_RECORD}" 0
          ${If} $R6 == ""
            DeleteRegKey SHELL_CONTEXT "${KEEP_RECORD}"
          ${EndIf}
        ${EndIf}
      ${EndIf}
    ${EndIf}
    StrCpy $keepAside ""
    Pop $R7
    Pop $R6
    Pop $R0
    ClearErrors
    ${If} $keepErrors == 1
      SetErrors
    ${EndIf}
  FunctionEnd

  ; Empties $keepFrom of user files. $keepFailed names the entry that would not move.
  Function ${UN}keepUserFilesAside
    Push $R0
    Push $R6
    Push $R7
    Push $R8
    Push $R9
    StrCpy $keepFailed ""
    StrCpy $keepAside ""
    ${If} $keepFrom != ""
    ${AndIf} ${FileExists} "$keepFrom\*.*"
      ; One above the highest in use: the number tells which is newest.
      StrCpy $R0 ${KEEP_MAX}
      ${While} $R0 >= 0
        ${If} ${FileExists} "$keepFrom${KEEP_SUFFIX}$R0\*.*"
          ${ExitWhile}
        ${EndIf}
        IntOp $R0 $R0 - 1
      ${EndWhile}
      IntOp $R0 $R0 + 1
      StrCpy $keepAside "$keepFrom${KEEP_SUFFIX}$R0"
      StrCpy $R7 "$keepFrom"
      StrCpy $R6 "$keepAside"
      FindFirst $keepFind $keepName "$keepFrom\*.*"
      ${DoWhile} $keepName != ""
        ${If} $keepName != "."
        ${AndIf} $keepName != ".."
          !insertmacro keepIsOurs
          ${If} $R9 == 0
            CreateDirectory "$keepAside"
            ; Nothing moves without a record to find it by, or past the last number.
            ClearErrors
            WriteRegStr SHELL_CONTEXT "${KEEP_RECORD}" "$keepFrom" "1"
            ${If} ${Errors}
            ${OrIf} $R0 > ${KEEP_MAX}
              StrCpy $keepFailed "$keepFrom\$keepName"
              RMDir "$keepAside"
            ${Else}
              !insertmacro keepMove
            ${EndIf}
            ${If} $keepFailed != ""
              ${ExitDo}
            ${EndIf}
          ${EndIf}
        ${EndIf}
        FindNext $keepFind $keepName
      ${Loop}
      FindClose $keepFind
    ${EndIf}
    ClearErrors
    Pop $R9
    Pop $R8
    Pop $R7
    Pop $R6
    Pop $R0
  FunctionEnd
!macroend

!ifndef BUILD_UNINSTALLER
  !insertmacro keepFunctions ""

  Function keepFinishOthers
    Push $R1
    Push $R2
    StrCpy $R1 0
    ${Do}
      ClearErrors
      EnumRegValue $keepFrom SHELL_CONTEXT "${KEEP_RECORD}" $R1
      ${If} ${Errors}
      ${OrIf} $keepFrom == ""
        ${ExitDo}
      ${EndIf}
      ClearErrors
      Call keepUserFilesBack
      ; A finished one is removed, which moves the next one into its place.
      ReadRegStr $R2 SHELL_CONTEXT "${KEEP_RECORD}" "$keepFrom"
      ${If} $R2 != ""
        IntOp $R1 $R1 + 1
      ${EndIf}
    ${Loop}
    ClearErrors
    Pop $R2
    Pop $R1
  FunctionEnd

  !macro customBeforeUninstallOldVersion ROOT_KEY
    StrCpy $keepOwnOnly 0
    ; First finish an update that was cut off, wherever this one installs to.
    Call keepFinishOthers
    !insertmacro readReg $keepFrom "${ROOT_KEY}" "${INSTALL_REGISTRY_KEY}" InstallLocation
    Call keepUserFilesAside
    ${If} $keepFailed != ""
      Call keepUserFilesBack
      MessageBox MB_OK|MB_ICONSTOP "VoiceStudio was not updated, so that your files stay safe. Setup could not move $keepFailed, which is stored in the app's folder. Close every program using it and run setup again." /SD IDOK
      SetErrorLevel 2
      Quit
    ${EndIf}
  !macroend

  !macro customAfterUninstallOldVersion
    Call keepUserFilesBack
  !macroend
!else
  !insertmacro keepFunctions "un."

  !macro customRemoveFiles
    StrCpy $keepFrom "$INSTDIR"
    ${If} ${isUpdated}
      StrCpy $keepOwnOnly 1
    ${EndIf}
    SetOutPath $TEMP
    Call un.keepUserFilesAside
    ${If} $keepFailed != ""
      Call un.keepUserFilesBack
      MessageBox MB_OK|MB_ICONSTOP "VoiceStudio was not removed, so that your files stay safe. $keepFailed is in use. Close every program using it and try again." /SD IDOK
      Abort
    ${EndIf}

    ; From here to the RMDir: electron-builder's own steps (templates/nsis/uninstaller.nsh).
    ${If} ${isUpdated}
      CreateDirectory "$PLUGINSDIR\old-install"
      Push ""
      Call un.atomicRMDir
      Pop $R0
      ${If} $R0 != 0
        DetailPrint "File is busy, aborting: $R0"
        Push ""
        Call un.restoreFiles
        Pop $R0
        Call un.keepUserFilesBack
        Abort `Can't rename "$INSTDIR" to "$PLUGINSDIR\old-install".`
      ${EndIf}
    ${EndIf}
    RMDir /r $INSTDIR

    Call un.keepUserFilesBack
    ${IfNot} ${isUpdated}
    ${AndIf} ${FileExists} "$INSTDIR\*.*"
      MessageBox MB_OK|MB_ICONINFORMATION "Your own files in $INSTDIR were kept." /SD IDOK
    ${EndIf}
  !macroend
!endif
