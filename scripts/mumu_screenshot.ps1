param([switch]$Check)

$ErrorActionPreference = 'Stop'
Add-Type -ReferencedAssemblies System.Drawing,System.Windows.Forms -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

public static class MumuScreenshot
{
    private const int CaptureKey = 1;
    private const int QuitKey = 2;
    private const int HotkeyMessage = 0x0312;
    private const uint CtrlShiftNoRepeat = 0x4006;

    [StructLayout(LayoutKind.Sequential)]
    private struct Point { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Message
    {
        public IntPtr Window;
        public uint Number;
        public UIntPtr WParam;
        public IntPtr LParam;
        public uint Time;
        public Point Position;
        public uint Private;
    }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);
    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr window, int id);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern int GetMessage(out Message message, IntPtr window, uint min, uint max);
    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out int processId);
    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr window, out Rect bounds);
    [DllImport("user32.dll")]
    private static extern bool ClientToScreen(IntPtr window, ref Point origin);
    [DllImport("user32.dll")]
    private static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);

    public static void Run()
    {
        if (!RegisterHotKey(IntPtr.Zero, CaptureKey, CtrlShiftNoRepeat, (uint)Keys.F8))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        try
        {
            if (!RegisterHotKey(IntPtr.Zero, QuitKey, CtrlShiftNoRepeat, (uint)Keys.F9))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            try
            {
                Message message;
                int status;
                while ((status = GetMessage(out message, IntPtr.Zero, 0, 0)) > 0)
                {
                    if (message.Number != HotkeyMessage) continue;
                    if (message.WParam.ToUInt64() == QuitKey) break;
                    if (message.WParam.ToUInt64() != CaptureKey) continue;
                    try { CaptureForeground(); }
                    catch (Exception) { System.Media.SystemSounds.Hand.Play(); }
                }
                if (status < 0) throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            finally { UnregisterHotKey(IntPtr.Zero, QuitKey); }
        }
        finally { UnregisterHotKey(IntPtr.Zero, CaptureKey); }
    }

    private static void CaptureForeground()
    {
        IntPtr window = GetForegroundWindow();
        int processId;
        if (window == IntPtr.Zero || GetWindowThreadProcessId(window, out processId) == 0) return;
        using (Process process = Process.GetProcessById(processId))
        {
            if (!String.Equals(process.ProcessName, "MuMuNxMain", StringComparison.OrdinalIgnoreCase) &&
                !String.Equals(process.ProcessName, "MuMuPlayer", StringComparison.OrdinalIgnoreCase) &&
                !String.Equals(process.ProcessName, "NemuPlayer", StringComparison.OrdinalIgnoreCase))
            {
                System.Media.SystemSounds.Hand.Play();
                return;
            }
        }

        IntPtr previous = SetThreadDpiAwarenessContext(new IntPtr(-4));
        try
        {
            Point origin = new Point();
            Rect client;
            if (!GetClientRect(window, out client) || !ClientToScreen(window, ref origin)) return;
            int width = client.Right - client.Left;
            int height = client.Bottom - client.Top;
            Rectangle bounds = new Rectangle(origin.X, origin.Y, width, height);
            if (width <= 0 || height <= 0 || width > 4096 || height > 4096 ||
                !Screen.FromRectangle(bounds).Bounds.Contains(bounds))
            {
                System.Media.SystemSounds.Hand.Play();
                return;
            }
            using (Bitmap image = new Bitmap(width, height))
            {
                using (Graphics graphics = Graphics.FromImage(image))
                {
                    if (GetForegroundWindow() != window) return;
                    graphics.CopyFromScreen(origin.X, origin.Y, 0, 0, bounds.Size);
                }
                if (GetForegroundWindow() != window) return;
                Clipboard.SetImage(image);
            }
            System.Media.SystemSounds.Asterisk.Play();
        }
        finally { if (previous != IntPtr.Zero) SetThreadDpiAwarenessContext(previous); }
    }
}
'@

if ($Check) { return }
if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') {
    throw '请使用 Windows PowerShell -STA 启动。'
}
Write-Host 'MuMu 在前台时按 Ctrl+Shift+F8 截图，回网站按 Ctrl+V 粘贴。按 Ctrl+Shift+F9 退出。'
[MumuScreenshot]::Run()
