; Instalador de Flash Copia (Inno Setup 6). No pide permisos de administrador.
#ifndef MyVersion
  #define MyVersion "1.0.0"
#endif

[Setup]
AppId={{4E6F2B1D-8A3C-4F0E-9B7A-6C2D51F0A7E3}
AppName=Flash Copia
AppVersion={#MyVersion}
AppPublisher=Flash Copia (gratis)
DefaultDirName={localappdata}\Programs\Flash Copia
DefaultGroupName=Flash Copia
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\salida
OutputBaseFilename=FlashCopia-Instalador
SetupIconFile=..\app\icono.ico
UninstallDisplayIcon={app}\FlashCopia.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "inicio"; Description: "Iniciar con Windows y usar Flash Copia al pegar archivos (Ctrl+V)"; GroupDescription: "Flash Copia por defecto:"
Name: "escritorio"; Description: "Crear un icono en el escritorio"; GroupDescription: "Iconos:"

[Files]
Source: "..\dist\FlashCopia\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Flash Copia"; Filename: "{app}\FlashCopia.exe"
Name: "{group}\Desinstalar Flash Copia"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Flash Copia"; Filename: "{app}\FlashCopia.exe"; Tasks: escritorio
Name: "{usersendto}\Flash Copia (copiar a…)"; Filename: "{app}\FlashCopia.exe"; Parameters: "--copiar-a"; IconFilename: "{app}\FlashCopia.exe"
Name: "{usersendto}\Flash Copia (mover a…)"; Filename: "{app}\FlashCopia.exe"; Parameters: "--mover-a"; IconFilename: "{app}\FlashCopia.exe"

[Registry]
; Clic derecho en una carpeta o en el fondo de una carpeta: «Pegar con Flash Copia»
Root: HKCU; Subkey: "Software\Classes\Directory\Background\shell\FlashCopiaPegar"; ValueType: string; ValueName: ""; ValueData: "Pegar con Flash Copia"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Directory\Background\shell\FlashCopiaPegar"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\FlashCopia.exe"
Root: HKCU; Subkey: "Software\Classes\Directory\Background\shell\FlashCopiaPegar\command"; ValueType: string; ValueName: ""; ValueData: """{app}\FlashCopia.exe"" --pegar ""%V"""
Root: HKCU; Subkey: "Software\Classes\Directory\shell\FlashCopiaPegar"; ValueType: string; ValueName: ""; ValueData: "Pegar dentro con Flash Copia"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Directory\shell\FlashCopiaPegar"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\FlashCopia.exe"
Root: HKCU; Subkey: "Software\Classes\Directory\shell\FlashCopiaPegar\command"; ValueType: string; ValueName: ""; ValueData: """{app}\FlashCopia.exe"" --pegar ""%1"""
Root: HKCU; Subkey: "Software\Classes\Drive\shell\FlashCopiaPegar"; ValueType: string; ValueName: ""; ValueData: "Pegar con Flash Copia"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Drive\shell\FlashCopiaPegar"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\FlashCopia.exe"
Root: HKCU; Subkey: "Software\Classes\Drive\shell\FlashCopiaPegar\command"; ValueType: string; ValueName: ""; ValueData: """{app}\FlashCopia.exe"" --pegar ""%1"""
; Arrancar con Windows, escondido junto al reloj
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Flash Copia"; ValueData: """{app}\FlashCopia.exe"" --bandeja"; Flags: uninsdeletevalue; Tasks: inicio

[Run]
Filename: "{app}\FlashCopia.exe"; Parameters: "--bandeja"; Flags: nowait runasoriginaluser; Tasks: inicio
Filename: "{app}\FlashCopia.exe"; Description: "Abrir Flash Copia ahora"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/im FlashCopia.exe /f"; Flags: runhidden; RunOnceId: "CerrarFlashCopia"
