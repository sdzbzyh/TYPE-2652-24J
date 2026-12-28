using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

namespace Type2652BiosUpdater
{
    internal static class Verifier
    {
        public const int ExpectedRomSize = 524288;
        public const string ExpectedRomName = "IBM-1EET73WW(1.19).rom";
        public const string ExpectedFl1Name = "$0182000.FL1";
        public const string ExpectedRomSha256 = "70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903";
        public const string ExpectedFl1Sha256 = "0d432098bc9939461c122db5568e949a10fe7daaa3f38f8287aa8c06afa24f0c";

        public static string ComputeSha256(string path)
        {
            using (var stream = File.OpenRead(path))
            using (var sha = SHA256.Create())
            {
                var hash = sha.ComputeHash(stream);
                var sb = new StringBuilder(hash.Length * 2);
                foreach (var b in hash)
                {
                    sb.Append(b.ToString("x2"));
                }
                return sb.ToString();
            }
        }

        public static bool VerifyHeader(string path, byte[] expectedAsciiPrefix)
        {
            var buf = new byte[expectedAsciiPrefix.Length];
            using (var fs = File.OpenRead(path))
            {
                if (fs.Read(buf, 0, buf.Length) != buf.Length) return false;
            }
            for (int i = 0; i < expectedAsciiPrefix.Length; i++)
            {
                if (buf[i] != expectedAsciiPrefix[i]) return false;
            }
            return true;
        }

        public static bool RunChecks(string baseDir, out string summary)
        {
            var sb = new StringBuilder();
            bool ok = true;

            sb.AppendLine("Target System : IBM ThinkPad TYPE-2652-24J");
            sb.AppendLine("BIOS Version  : 1EET73WW (v1.19, 2006-10-16)");
            sb.AppendLine("EC Reference  : $0182000.FL2 (1EHT20WW, read-only reference)");
            sb.AppendLine("------------------------------------------------------------");

            string romPath = Path.Combine(baseDir, ExpectedRomName);
            if (File.Exists(romPath))
            {
                long size = new FileInfo(romPath).Length;
                string sha = ComputeSha256(romPath);
                bool match = (size == ExpectedRomSize) && sha.Equals(ExpectedRomSha256, StringComparison.OrdinalIgnoreCase);
                sb.AppendLine(string.Format("[ROM] {0} | {1:N0} B | SHA256={2}... | {3}",
                    ExpectedRomName, size, sha.Substring(0, 12), match ? "OK" : "MODIFIED/MISMATCH"));
                if (size != ExpectedRomSize) ok = false;
            }
            else
            {
                sb.AppendLine("[ROM] MISSING: " + ExpectedRomName);
                ok = false;
            }

            string fl1Path = Path.Combine(baseDir, ExpectedFl1Name);
            if (File.Exists(fl1Path))
            {
                long size = new FileInfo(fl1Path).Length;
                string sha = ComputeSha256(fl1Path);
                bool headerOk = VerifyHeader(fl1Path, Encoding.ASCII.GetBytes("BCPVPD"));
                bool match = headerOk && sha.Equals(ExpectedFl1Sha256, StringComparison.OrdinalIgnoreCase);
                sb.AppendLine(string.Format("[FL1] {0} | {1:N0} B | BCPVPD={2} | SHA256={3}... | {4}",
                    ExpectedFl1Name, size, headerOk ? "OK" : "BAD", sha.Substring(0, 12), match ? "OK" : "MODIFIED/MISMATCH"));
                if (!headerOk) ok = false;
            }
            else
            {
                sb.AppendLine("[FL1] MISSING: " + ExpectedFl1Name);
                ok = false;
            }

            string flasherPath = Path.Combine(baseDir, "BIOSUPTP.EXE");
            sb.AppendLine(File.Exists(flasherPath)
                ? "[FLASHER] Detected BIOSUPTP.EXE (ready for confirmed launch)"
                : "[FLASHER] BIOSUPTP.EXE not found (export FL1 or use programmer)");

            summary = sb.ToString();
            return ok;
        }
    }

    internal sealed class UpdaterForm : Form
    {
        private readonly string _baseDir;
        private readonly TextBox _logBox;
        private readonly Label _statusLabel;
        private readonly Button _flashBtn;
        private readonly bool _checksOk;

        public UpdaterForm(string baseDir)
        {
            _baseDir = baseDir;
            Text = "IBM ThinkPad TYPE-2652-24J BIOS Update Utility";
            Size = new Size(640, 420);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;

            var title = new Label
            {
                Text = "ThinkPad TYPE-2652-24J — BIOS Update Utility (1EET73WW v1.19)",
                Font = new Font("Segoe UI", 11F, FontStyle.Bold),
                AutoSize = true,
                Location = new Point(16, 14)
            };
            Controls.Add(title);

            var warn = new Label
            {
                Text = "Ensure AC power is connected and a hardware backup exists before flashing.",
                ForeColor = Color.DarkRed,
                AutoSize = true,
                Location = new Point(16, 40)
            };
            Controls.Add(warn);

            _logBox = new TextBox
            {
                Multiline = true,
                ReadOnly = true,
                ScrollBars = ScrollBars.Vertical,
                Font = new Font("Consolas", 9.5F),
                Location = new Point(16, 68),
                Size = new Size(592, 230)
            };
            Controls.Add(_logBox);

            _statusLabel = new Label
            {
                AutoSize = true,
                Font = new Font("Segoe UI", 9.5F, FontStyle.Bold),
                Location = new Point(16, 308)
            };
            Controls.Add(_statusLabel);

            var exportBtn = new Button
            {
                Text = "Export FL1...",
                Size = new Size(120, 32),
                Location = new Point(16, 336)
            };
            exportBtn.Click += OnExportClick;
            Controls.Add(exportBtn);

            _flashBtn = new Button
            {
                Text = "Launch BIOSUPTP.EXE",
                Size = new Size(170, 32),
                Location = new Point(146, 336)
            };
            _flashBtn.Click += OnLaunchFlasher;
            Controls.Add(_flashBtn);

            var closeBtn = new Button
            {
                Text = "Close",
                Size = new Size(100, 32),
                Location = new Point(508, 336)
            };
            closeBtn.Click += (s, e) => Close();
            Controls.Add(closeBtn);

            string summary;
            _checksOk = Verifier.RunChecks(_baseDir, out summary);
            _logBox.Text = summary;
            _statusLabel.Text = _checksOk ? "Status: Package verification PASSED" : "Status: Package verification FAILED";
            _statusLabel.ForeColor = _checksOk ? Color.DarkGreen : Color.DarkRed;
            _flashBtn.Enabled = _checksOk && File.Exists(Path.Combine(_baseDir, "BIOSUPTP.EXE"));
        }

        private void OnExportClick(object sender, EventArgs e)
        {
            string fl1Path = Path.Combine(_baseDir, Verifier.ExpectedFl1Name);
            if (!File.Exists(fl1Path))
            {
                MessageBox.Show("FL1 image not found.", "Export", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
            using (var dlg = new SaveFileDialog { FileName = Verifier.ExpectedFl1Name, Filter = "FL1 BIOS Image (*.FL1)|*.FL1|All Files (*.*)|*.*" })
            {
                if (dlg.ShowDialog() == DialogResult.OK)
                {
                    File.Copy(fl1Path, dlg.FileName, true);
                    MessageBox.Show("Exported verified FL1 image to:\n" + dlg.FileName, "Export Complete", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
            }
        }

        private void OnLaunchFlasher(object sender, EventArgs e)
        {
            string flasher = Path.Combine(_baseDir, "BIOSUPTP.EXE");
            if (!File.Exists(flasher)) return;
            var res = MessageBox.Show(
                "You are about to launch the official flasher BIOSUPTP.EXE.\n\nMake sure AC power is connected, battery is charged, and you have a backup.\nContinue?",
                "Confirm BIOS Flash",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning);
            if (res == DialogResult.Yes)
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = flasher,
                    WorkingDirectory = _baseDir,
                    UseShellExecute = true
                });
            }
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            bool dryRun = false;
            string exportPath = null;

            for (int i = 0; i < args.Length; i++)
            {
                if (args[i].Equals("--dry-run", StringComparison.OrdinalIgnoreCase))
                {
                    dryRun = true;
                }
                else if (args[i].Equals("--export-fl1", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    exportPath = args[++i];
                }
            }

            if (dryRun || !string.IsNullOrEmpty(exportPath))
            {
                string summary;
                bool ok = Verifier.RunChecks(baseDir, out summary);
                Console.WriteLine(summary);
                if (!ok) return 1;
                if (!string.IsNullOrEmpty(exportPath))
                {
                    string fl1Path = Path.Combine(baseDir, Verifier.ExpectedFl1Name);
                    Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(exportPath)));
                    File.Copy(fl1Path, exportPath, true);
                    Console.WriteLine("[EXPORT] Copied FL1 to " + exportPath);
                }
                return 0;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new UpdaterForm(baseDir));
            return 0;
        }
    }
}
