using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.ComponentModel;
using System.Text;
using System.Windows.Forms;

// Exercise the packaged installer's real backend and WinForms progress handler without opening a window.
internal static class ProgressProbe
{
    [STAThread]
    static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        string path = Path.GetFullPath(args[0]);
        string game = Path.GetDirectoryName(path);
        var assembly = Assembly.LoadFile(path);
        var mainWindow = assembly.GetType("PatchWindow", true);
        var progressWindow = assembly.GetType("ProgressWindow", true);
        var run = assembly.GetType("Installer", true).GetMethod("Run", BindingFlags.NonPublic | BindingFlags.Static);
        const BindingFlags instance = BindingFlags.NonPublic | BindingFlags.Instance;
        bool restoring = Array.IndexOf(args, "/restore") >= 0;
        var constructor = progressWindow.GetConstructor(instance, null, new Type[] { typeof(bool) }, null);
        using (var main = (Form)Activator.CreateInstance(mainWindow, true))
        using (var form = (Form)constructor.Invoke(new object[] { restoring }))
        using (var locked = Array.IndexOf(args, "/lock-registration") < 0 ? null :
               File.Open(Path.Combine(game, "cementfiles.p3d"), FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            if (main.Text != "虐杀原形汉化补丁v0.2.15" || form.Text != main.Text ||
                main.Controls.Count != 2 || !(main.Controls["InstallButton"] is Button) ||
                main.Controls["InstallButton"].Text != "安装" || !(main.Controls["RestoreButton"] is Button) ||
                main.Controls["RestoreButton"].Text != "还原")
                throw new InvalidOperationException("Unexpected installer main window");
            var bar = (ProgressBar)form.Controls["OperationProgress"];
            var label = (Label)form.Controls["ProgressPercent"];
            var worker = (BackgroundWorker)progressWindow.GetField("worker", instance).GetValue(form);
            var changed = typeof(BackgroundWorker).GetMethod("OnProgressChanged", instance);
            var completed = typeof(BackgroundWorker).GetMethod("OnRunWorkerCompleted", instance);
            if (!worker.WorkerReportsProgress || form.Controls.Count != 2 || bar.GetType() != typeof(ProgressBar) ||
                form.FormBorderStyle != FormBorderStyle.FixedDialog || form.ShowInTaskbar ||
                bar.Style != ProgressBarStyle.Continuous || bar.Minimum != 0 || bar.Maximum != 100 ||
                bar.Value != 0 || label.Text != "0%" || bar.Right > label.Left ||
                Math.Abs((bar.Top + bar.Height / 2) - (label.Top + label.Height / 2)) > 1)
                throw new InvalidOperationException("Invalid progress bar configuration");
            // Allocate a native handle offscreen so completion must actually destroy the window.
            if (form.Handle == IntPtr.Zero || form.Visible)
                throw new InvalidOperationException("Expected a hidden test window");
            int percentAtClose = -1;
            string labelAtClose = null;
            form.HandleDestroyed += delegate { percentAtClose = bar.Value; labelAtClose = label.Text; };
            Action<int, string> observe = delegate(int value, string message)
            {
                if (value < 100)
                {
                    changed.Invoke(worker, new object[] { new ProgressChangedEventArgs(value, null) });
                    if (bar.Value != value || label.Text != value.ToString(CultureInfo.CurrentCulture) + "%")
                        throw new InvalidOperationException("Progress did not reach the window controls");
                }
                else if (File.Exists(Path.Combine(game, @"PrototypeZh\setup.pending")))
                    throw new InvalidOperationException("Completed before commit");
                Console.WriteLine(value.ToString(CultureInfo.InvariantCulture) + "\t" + message);
            };
            Func<bool> confirm = delegate { return Array.IndexOf(args, "/accept-risk") >= 0; };
            object result = run.Invoke(null, new object[] { restoring, confirm, observe });
            int code = (int)result.GetType().GetField("Code", instance).GetValue(result);
            int expected = code == 0 ? 100 : bar.Value;
            completed.Invoke(worker, new object[] { new RunWorkerCompletedEventArgs(result, null, false) });
            if (!Object.ReferenceEquals(progressWindow.GetProperty("Outcome", instance).GetValue(form, null), result) ||
                form.IsHandleCreated || !form.IsDisposed || percentAtClose != expected ||
                labelAtClose != expected.ToString(CultureInfo.CurrentCulture) + "%")
                throw new InvalidOperationException("Progress window did not close with the reported outcome");
            return code;
        }
    }
}
