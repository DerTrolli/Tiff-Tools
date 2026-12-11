using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace TiffMergerLauncher
{
    static class Program
    {
        const string AppName = "TIFF Tools";
        const string InnerExe = "TIFFTools.exe";

        static string QuoteArg(string a)
        {
            if (a.Length > 0 && a.IndexOfAny(new char[] { ' ', '\t', '\n', '\v', '"' }) < 0) return a;
            StringBuilder sb = new StringBuilder("\"");
            int bs = 0;
            foreach (char c in a)
            {
                if (c == '\\') { bs++; continue; }
                if (c == '"') { sb.Append('\\', bs * 2 + 1); sb.Append('"'); }
                else { sb.Append('\\', bs); sb.Append(c); }
                bs = 0;
            }
            sb.Append('\\', bs * 2);
            sb.Append('"');
            return sb.ToString();
        }

        static string BuildArgs(string[] args)
        {
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(' ');
                sb.Append(QuoteArg(args[i]));
            }
            return sb.ToString();
        }

        static string ReadHash()
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream s = asm.GetManifestResourceStream("app.hash"))
            using (StreamReader r = new StreamReader(s))
                return r.ReadToEnd().Trim();
        }

        static void Launch(string dir, string[] args)
        {
            ProcessStartInfo psi = new ProcessStartInfo(Path.Combine(dir, InnerExe), BuildArgs(args));
            psi.WorkingDirectory = dir;
            psi.UseShellExecute = false;
            Process.Start(psi);
        }

        static void Extract(string tmp)
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            Directory.CreateDirectory(tmp);
            using (Stream s = asm.GetManifestResourceStream("app.zip"))
            using (ZipArchive z = new ZipArchive(s, ZipArchiveMode.Read))
            {
                string root = Path.GetFullPath(tmp).TrimEnd('\\') + "\\";
                foreach (ZipArchiveEntry e in z.Entries)
                {
                    string dest = Path.GetFullPath(Path.Combine(tmp, e.FullName.Replace('/', '\\')));
                    if (!dest.StartsWith(root, StringComparison.OrdinalIgnoreCase)) continue;
                    if (e.FullName.EndsWith("/") || e.Name.Length == 0)
                    {
                        Directory.CreateDirectory(dest);
                        continue;
                    }
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    using (Stream o = new FileStream(dest, FileMode.Create, FileAccess.Write, FileShare.None, 81920))
                    using (Stream i = e.Open())
                        i.CopyTo(o);
                }
            }
        }

        static void Cleanup(string appRoot, string keep)
        {
            try
            {
                foreach (string d in Directory.GetDirectories(appRoot))
                {
                    if (string.Equals(Path.GetFileName(d), keep, StringComparison.OrdinalIgnoreCase)) continue;
                    try { Directory.Delete(d, true); } catch { }
                }
            }
            catch { }
        }

        static Form MakeSplash(out Action onDone)
        {
            Form f = new Form();
            f.FormBorderStyle = FormBorderStyle.None;
            f.StartPosition = FormStartPosition.CenterScreen;
            f.ClientSize = new Size(420, 140);
            f.BackColor = Color.FromArgb(30, 30, 34);
            f.ShowInTaskbar = true;
            f.Text = AppName;
            f.TopMost = true;
            try { f.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            f.Paint += delegate(object o, PaintEventArgs e)
            {
                using (Pen p = new Pen(Color.FromArgb(70, 70, 78)))
                    e.Graphics.DrawRectangle(p, 0, 0, f.Width - 1, f.Height - 1);
            };
            int tx = 24;
            if (f.Icon != null)
            {
                PictureBox pb = new PictureBox();
                pb.Image = new Icon(f.Icon, 48, 48).ToBitmap();
                pb.SizeMode = PictureBoxSizeMode.CenterImage;
                pb.Bounds = new Rectangle(22, 26, 52, 52);
                pb.BackColor = Color.Transparent;
                f.Controls.Add(pb);
                tx = 84;
            }
            Label l1 = new Label();
            l1.Text = "TIFF Tools wird vorbereitet\u2026";
            l1.ForeColor = Color.FromArgb(240, 240, 245);
            l1.Font = new Font("Segoe UI", 14f, FontStyle.Regular);
            l1.AutoSize = false;
            l1.Bounds = new Rectangle(tx, 28, 420 - tx - 16, 28);
            f.Controls.Add(l1);
            Label l2 = new Label();
            l2.Text = "Nur beim ersten Start \u2013 einen Moment bitte.";
            l2.ForeColor = Color.FromArgb(150, 150, 160);
            l2.Font = new Font("Segoe UI", 9f);
            l2.AutoSize = false;
            l2.Bounds = new Rectangle(tx, 58, 420 - tx - 16, 20);
            f.Controls.Add(l2);
            ProgressBar pbar = new ProgressBar();
            pbar.Style = ProgressBarStyle.Marquee;
            pbar.MarqueeAnimationSpeed = 30;
            pbar.Bounds = new Rectangle(24, 104, 372, 8);
            f.Controls.Add(pbar);
            onDone = delegate { };
            return f;
        }

        [STAThread]
        static int Main(string[] args)
        {
            string appRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), AppName + "\\app");
            string hash = "unknown";
            string finalDir = appRoot;
            try
            {
                hash = ReadHash();
                finalDir = Path.Combine(appRoot, hash);
                string ready = Path.Combine(finalDir, ".ready");
                if (File.Exists(ready))
                {
                    Launch(finalDir, args);
                    return 0;
                }

                Directory.CreateDirectory(appRoot);
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                bool createdNew;
                Exception error = null;
                using (Mutex mtx = new Mutex(false, "Local\\TIFFToolsLauncher_" + hash, out createdNew))
                {
                    Action unused;
                    Form splash = MakeSplash(out unused);
                    string tmp = finalDir + ".tmp-" + Process.GetCurrentProcess().Id;
                    Thread worker = new Thread(delegate()
                    {
                        bool owned = false;
                        try
                        {
                            try { owned = mtx.WaitOne(); } catch (AbandonedMutexException) { owned = true; }
                            if (!File.Exists(ready))
                            {
                                if (Directory.Exists(finalDir))
                                {
                                    // incomplete leftover (no .ready): replace it
                                    try { Directory.Delete(finalDir, true); } catch { }
                                }
                                Extract(tmp);
                                try { Directory.Move(tmp, finalDir); }
                                catch (IOException)
                                {
                                    if (!Directory.Exists(finalDir)) throw;
                                }
                                if (Directory.Exists(tmp)) { try { Directory.Delete(tmp, true); } catch { } }
                                File.WriteAllText(ready, hash);
                            }
                        }
                        catch (Exception ex) { error = ex; }
                        finally
                        {
                            if (owned) { try { mtx.ReleaseMutex(); } catch { } }
                            try { splash.BeginInvoke(new MethodInvoker(delegate { splash.Close(); })); } catch { }
                        }
                    });
                    worker.IsBackground = true;
                    worker.SetApartmentState(ApartmentState.MTA);
                    worker.Start();
                    Application.Run(splash);
                    worker.Join();
                }
                if (error != null) throw error;
                Launch(finalDir, args);
                Cleanup(appRoot, hash);
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show("TIFF Tools konnte nicht gestartet werden.\n\n" + ex.Message + "\n\nLocation:\n" + finalDir,
                    AppName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
