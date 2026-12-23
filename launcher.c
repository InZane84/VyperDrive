#define UNICODE
#define _UNICODE
#include <windows.h>
#include <wchar.h>
#include <stdio.h>
int WINAPI wWinMain(HINSTANCE h,HINSTANCE prev,LPWSTR cmd,int show){
    wchar_t root[32768],exe[32768],script[32768],line[32768];
    DWORD n=GetModuleFileNameW(NULL,root,32768);
    if (!n || n>=32768) return 1;
    wchar_t *slash=wcsrchr(root,L'\\');
    if(!slash)return 2;
    *slash=0;
    if(swprintf(exe,32768,L"%ls\\.venv\\Scripts\\pythonw.exe",root)<0) return 3;
    if(swprintf(script,32768,L"%ls\\windows_entry.py",root)<0) return 4;
    if(swprintf(line,32768,L"\"%ls\" \"%ls\" %ls",exe,script,cmd)<0)return 5;
    STARTUPINFOW si={0};PROCESS_INFORMATION pi={0};si.cb=sizeof(si);
    if(!CreateProcessW(exe,line,NULL,NULL,FALSE,0,NULL,root,&si,&pi)){
        MessageBoxW(NULL,L"Could not start the private Python runtime. See the VyperDrive PC port folder.",L"VyperDrive PC Port",MB_OK|MB_ICONERROR);
        return 6;
    }
    CloseHandle(pi.hThread);CloseHandle(pi.hProcess);return 0;
}
