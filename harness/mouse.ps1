param([int]$session,[int]$parent,[int]$src,[int]$dst,[int]$x,[int]$y)
$ErrorActionPreference='Stop'
if((Get-Process -Id $PID).SessionId -ne $session -or $session -eq $parent -or $parent -le 0 -or $session -le 0){throw 'seat'}
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class Mouse {
 [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] public static extern void mouse_event(int f,int x,int y,int data,int extra);
 [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(long p);
 [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr w,out int pid);
 public static int Hit(int x,int y){int pid; GetWindowThreadProcessId(WindowFromPoint(((long)y<<32)+x),out pid);return pid;}
}
"@
if((Get-Process -Id $src).SessionId -ne $session -or (Get-Process -Id $dst).SessionId -ne $session){throw 'Wrong process'}
if([Mouse]::Hit($x,$y) -ne $src -or [Mouse]::Hit(1080,476) -ne $dst){throw 'target'}
[void][Mouse]::SetCursorPos($x,$y)
Start-Sleep -Milliseconds 250
try{
 [Mouse]::mouse_event(2,0,0,0,0)
 Start-Sleep -Milliseconds 150
 for($i=1;$i -le 85;$i++){
  [void][Mouse]::SetCursorPos(($x+(1080-$x)*$i/85),($y+(476-$y)*$i/85))
  if($i -in 72,80,85){Write-Output ([Mouse]::Hit(1080,476))}
  Start-Sleep -Milliseconds 19
 }
 Start-Sleep -Milliseconds 800
 [void][Mouse]::SetCursorPos(1081,476)
 Write-Output ([Mouse]::Hit(1081,476))
}finally{[Mouse]::mouse_event(4,0,0,0,0)}
