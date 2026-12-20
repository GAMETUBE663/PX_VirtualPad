; PX VirtualPad installer (Inno Setup 6).  Built by build_exe_v1.bat:  ISCC /DMyAppVersion=1 setup_v1.iss
#ifndef MyAppVersion
  #define MyAppVersion "1"
#endif

[Setup]
AppId={{6F2B8C1A-4D7E-4B53-9A1C-5E0D3F7A92B4}
AppName=PX VirtualPad
AppVersion={#MyAppVersion}
AppPublisher=GAMETUBE663
; installed in the user's own folder so the program can save its settings next to the exe
DefaultDirName={localappdata}\Programs\PX VirtualPad
DefaultGroupName=PX VirtualPad
DisableProgramGroupPage=yes
; administrator is needed only to install the virtual gamepad driver (ViGEmBus)
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer_output
OutputBaseFilename=PX_VirtualPad_Setup
SetupIconFile=px_icon.ico
UninstallDisplayIcon={app}\PX_VirtualPad.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\PX_VirtualPad.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "vigem\ViGEmBusSetup_x64.msi"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedVigem

[Icons]
Name: "{group}\PX VirtualPad"; Filename: "{app}\PX_VirtualPad.exe"
Name: "{group}\Uninstall PX VirtualPad"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PX VirtualPad"; Filename: "{app}\PX_VirtualPad.exe"; Tasks: desktopicon

[Run]
Filename: "msiexec.exe"; Parameters: "/i ""{tmp}\ViGEmBusSetup_x64.msi"" /qn /norestart"; \
  StatusMsg: "Installing the virtual gamepad driver (ViGEmBus)..."; Check: NeedVigem; Flags: waituntilterminated
Filename: "{app}\PX_VirtualPad.exe"; Description: "Start PX VirtualPad"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
function NeedVigem: Boolean;
begin
  Result := not RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
end;
