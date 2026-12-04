// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
//
// RadioFoundry.exe: runs app\boot.pyw with the bundle's pythonw.exe, from the folder the exe is in, and returns. All the
// logic is in boot.pyw; this only gives the app an .exe with an icon to click.
//   x86_64-w64-mingw32-gcc -Os -s -mwindows -municode -o RadioFoundry.exe launcher.c launcher.res.o
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show)
{
	(void)inst; (void)prev; (void)show;
	wchar_t dir[MAX_PATH], cmd[3 * MAX_PATH + 1024];
	DWORD n = GetModuleFileNameW(NULL, dir, MAX_PATH);
	if (n == 0 || n >= MAX_PATH)
		return 1;
	wchar_t *slash = wcsrchr(dir, L'\\');
	if (slash)
		*slash = 0;
	swprintf(cmd, sizeof cmd / sizeof cmd[0], L"\"%ls\\runtime\\python\\pythonw.exe\" \"%ls\\app\\boot.pyw\" %ls", dir, dir,
		 args ? args : L"");
	STARTUPINFOW si = { sizeof si };
	PROCESS_INFORMATION pi;
	if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
		MessageBoxW(NULL, L"Non trovo runtime\\python\\pythonw.exe accanto a RadioFoundry.exe.\n"
			    L"runtime\\python\\pythonw.exe is missing next to RadioFoundry.exe.", L"RadioFoundry offline", MB_ICONERROR);
		return 1;
	}
	CloseHandle(pi.hThread);
	CloseHandle(pi.hProcess);
	return 0;
}
