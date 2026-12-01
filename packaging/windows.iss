[Setup]
AppId=LocalDailyReportAssistant
AppName=Local Daily Report Assistant
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\LocalDailyReportAssistant
DefaultGroupName=Local Daily Report Assistant
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputBaseFilename=LocalDailyReport-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
LicenseFile={#Payload}\_internal\ocr\models\LICENSE.txt
CloseApplications=yes

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Local Daily Report Assistant"; Filename: "{app}\LocalDailyReport.exe"
Name: "{group}\Indra OCR Model License"; Filename: "{app}\_internal\ocr\models\LICENSE.txt"

[Run]
Filename: "{app}\LocalDailyReport.exe"; Description: "Start Local Daily Report Assistant"; Flags: nowait postinstall skipifsilent
