using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Host the Windows Shell view in the secondary logon's process. Shell owns drag initiation.
public sealed class FolderView : Form
{
    [StructLayout(LayoutKind.Sequential)]
    struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    struct Settings { public uint Mode, Flags; }

    [ComImport, Guid("DFD3B6B5-C10C-4BE9-85F6-A66969F402F6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IExplorerBrowser
    {
        void Initialize(IntPtr parent, ref Rect bounds, ref Settings settings);
        void Destroy();
        void SetRect(IntPtr deferred, Rect bounds);
        void SetPropertyBag([MarshalAs(UnmanagedType.LPWStr)] string name);
        void SetEmptyText([MarshalAs(UnmanagedType.LPWStr)] string message);
        void SetFolderSettings(ref Settings settings);
        void Advise(IntPtr events, out uint cookie);
        void Unadvise(uint cookie);
        void SetOptions(uint flags);
        void GetOptions(out uint flags);
        void BrowseToIDList(IntPtr list, uint flags);
    }

    [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
    static extern void SHParseDisplayName(string path, IntPtr context, out IntPtr pidl,
                                          uint attributes, out uint result);

    readonly string folder;
    IExplorerBrowser browser;

    public FolderView(string title, string path)
    {
        Text = title;
        folder = path;
        StartPosition = FormStartPosition.Manual;
        SetBounds(18, 100, 720, 520);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        TopMost = true;
    }

    protected override void OnShown(EventArgs args)
    {
        base.OnShown(args);
        var type = Type.GetTypeFromCLSID(new Guid("71F96385-DDD6-48D3-A0C1-AE06E8B055FB"));
        browser = (IExplorerBrowser)Activator.CreateInstance(type);
        var rect = new Rect { Right=ClientSize.Width, Bottom=ClientSize.Height };
        var settings = new Settings { Mode=4, Flags=0 };
        browser.Initialize(Handle, ref rect, ref settings);
        browser.SetOptions(0x10 | 0x80); // EBO_NAVIGATEONCE | EBO_NOPERSISTVIEWSTATE
        IntPtr list;
        uint attributes;
        SHParseDisplayName(folder, IntPtr.Zero, out list, 0, out attributes);
        try { browser.BrowseToIDList(list, 0); }
        finally { Marshal.FreeCoTaskMem(list); }
    }

    protected override void OnFormClosing(FormClosingEventArgs args)
    {
        if (browser != null) {
            browser.Destroy();
            Marshal.FinalReleaseComObject(browser);
            browser = null;
        }
        base.OnFormClosing(args);
    }
}
