[Setup]
AppId=OceanDataStudio
AppName=Ocean Data Studio
AppVersion=0.3.1
DefaultDirName={localappdata}\Programs\OceanDataStudio
DefaultGroupName=Ocean Data Studio
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=OceanDataStudio-0.3.1-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\OceanDataStudio.exe
[Files]
Source: "..\dist\OceanDataStudio\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
[Icons]
Name: "{group}\Ocean Data Studio"; Filename: "{app}\OceanDataStudio.exe"
