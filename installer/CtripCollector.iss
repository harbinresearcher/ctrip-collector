#ifndef CollectorVersion
  #error Supply /DCollectorVersion=MAJOR.MINOR.PATCH
#endif
#ifndef CollectorBuildDir
  #error Supply /DCollectorBuildDir with the absolute PyInstaller onedir path
#endif
#ifndef CollectorChineseMessages
  #error Supply /DCollectorChineseMessages with the Inno ChineseSimplified.isl path
#endif

#define BuildDir AddBackslash(CollectorBuildDir)
#if !FileExists(BuildDir + "CtripCollector.exe") || !FileExists(BuildDir + "_internal\workbench.html")
  #error CollectorBuildDir must contain the executable and workbench resources
#endif
#if !FileExists(BuildDir + "_internal\uiautomator2\assets\u2.jar") || !FileExists(BuildDir + "_internal\playwright\driver\node.exe")
  #error CollectorBuildDir is missing Android or Playwright runtime resources
#endif

#define RuntimeDir "{app}\versions\" + CollectorVersion

[Setup]
AppId=CtripCollector.Desktop
AppName=携程采集工作台
AppVersion={#CollectorVersion}
AppPublisher=harbinresearcher
AppPublisherURL=https://github.com/harbinresearcher/ctrip-collector
VersionInfoVersion={#CollectorVersion}
DefaultDirName={localappdata}\Programs\CtripCollector
DisableProgramGroupPage=yes
UninstallDisplayIcon={#RuntimeDir}\CtripCollector.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
OutputDir=..\dist\installer
OutputBaseFilename=CtripCollector-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
RestartApplications=no

[Languages]
Name: "zhcn"; MessagesFile: "{#CollectorChineseMessages}"

[Files]
Source: "{#BuildDir}CtripCollector.exe"; DestDir: "{#RuntimeDir}"; Flags: ignoreversion
Source: "{#BuildDir}_internal\*"; DestDir: "{#RuntimeDir}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\携程采集工作台"; Filename: "{#RuntimeDir}\CtripCollector.exe"; Parameters: "--workbench --output ""{localappdata}\CtripCollector\data"""; WorkingDir: "{#RuntimeDir}"; Flags: runminimized
Name: "{autodesktop}\携程采集工作台"; Filename: "{#RuntimeDir}\CtripCollector.exe"; Parameters: "--workbench --output ""{localappdata}\CtripCollector\data"""; WorkingDir: "{#RuntimeDir}"; Flags: runminimized
