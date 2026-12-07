using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace OverField.RealmDemo {
    static class Program {
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

        [STAThread]
        static void Main(string[] args) {
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            string release = args.Length == 2 && args[0] == "--release" ? args[1] :
                File.Exists(Path.Combine(folder, "OFLauncher.exe")) ? folder :
                Path.Combine(folder, "..", "Release-0.7.3");
            Application.Run(new DemoWindow(Path.GetFullPath(release)));
        }
    }

    sealed class Illustration : Control {
        readonly Bitmap artwork;
        string scene, members, position;
        public Illustration() {
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            using (Stream data = Assembly.GetExecutingAssembly().GetManifestResourceStream("glade.jpg"))
            using (Image image = Image.FromStream(data)) artwork = new Bitmap(image);
            AccessibleName = "绿荫小憩插画";
        }
        public void SetScene(string id, string channel, string players, string x, string z) {
            scene = id;
            members = "频道 " + channel + "     ·     场内玩家 " + players;
            position = x.Length == 0 || z.Length == 0 ? "" : "X   " + x + "      Z   " + z;
            Invalidate();
        }
        protected override void OnPaint(PaintEventArgs e) {
            if (Width == 0 || Height == 0) return;
            float scale = Math.Max((float)Width / artwork.Width, (float)Height / artwork.Height);
            float w = Width / scale, h = Height / scale;
            e.Graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
            e.Graphics.DrawImage(artwork, ClientRectangle, (artwork.Width - w) * .5f,
                (artwork.Height - h) * .4f, w, h, GraphicsUnit.Pixel);
            if (String.IsNullOrEmpty(scene)) return;
            // This overlay displays only the current accepted scene snapshot.
            Graphics g = e.Graphics;
            float unit = g.DpiX / 96f, inset = 25 * unit, baseline = Height - inset;
            var shadeArea = new Rectangle(0, (int)(Height * .60), Width, (int)(Height * .40) + 1);
            using (var shade = new LinearGradientBrush(shadeArea, Color.Transparent, Color.FromArgb(228, 19, 40, 29), 90f))
                g.FillRectangle(shade, shadeArea);
            using (var label = new Font("Microsoft YaHei UI", 9))
            using (var title = new Font("Microsoft YaHei UI", 19, FontStyle.Bold)) {
                float line = 23 * unit, detailBottom = position.Length == 0 ? baseline - line : baseline - 2 * line;
                g.DrawString("首场景快照", label, Brushes.White, inset, detailBottom - 62 * unit);
                g.DrawString("场景 " + scene, title, Brushes.White, inset - 2 * unit, detailBottom - 43 * unit);
                g.DrawString(members, label, Brushes.White, inset, detailBottom);
                if (position.Length != 0) g.DrawString(position, label, Brushes.White, inset, detailBottom + line);
            }
        }
        protected override void Dispose(bool disposing) {
            if (disposing) artwork.Dispose();
            base.Dispose(disposing);
        }
    }

    sealed class ActionButton : Button {
        readonly bool primary;
        public ActionButton(bool primary) {
            this.primary = primary;
            SetStyle(ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer, true);
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            Cursor = Cursors.Hand;
        }
        protected override void OnPaint(PaintEventArgs e) {
            Rectangle rect = new Rectangle(1, 1, Width - 3, Height - 3);
            int radius = Math.Max(10, Height / 2);
            using (var shape = new GraphicsPath()) {
                shape.AddArc(rect.Left, rect.Top, radius, radius, 180, 90);
                shape.AddArc(rect.Right - radius, rect.Top, radius, radius, 270, 90);
                shape.AddArc(rect.Right - radius, rect.Bottom - radius, radius, radius, 0, 90);
                shape.AddArc(rect.Left, rect.Bottom - radius, radius, radius, 90, 90);
                shape.CloseFigure();
                bool hover = ClientRectangle.Contains(PointToClient(MousePosition));
                Color fill = primary ? (Enabled ? (hover ? DemoWindow.Ink : DemoWindow.Green) :
                    Color.FromArgb(215, 222, 211)) : (hover && Enabled ? DemoWindow.Wash : DemoWindow.Paper);
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (var brush = new SolidBrush(fill)) e.Graphics.FillPath(brush, shape);
                if (!primary) using (var pen = new Pen(DemoWindow.Line)) e.Graphics.DrawPath(pen, shape);
            }
            TextRenderer.DrawText(e.Graphics, Text, Font, rect, Enabled ?
                (primary ? Color.White : DemoWindow.Green) : DemoWindow.Muted,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);
            if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(e.Graphics, Rectangle.Inflate(rect, -7, -6));
        }
        protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); Invalidate(); }
        protected override void OnMouseLeave(EventArgs e) { base.OnMouseLeave(e); Invalidate(); }
    }

    sealed class Step : Control {
        readonly string label;
        readonly Font detailFont;
        public string Detail;
        public int State; // 0 waiting, 1 active, 2 confirmed, 3 rejected
        public bool Last;
        public Step(string label, Font font, Font detailFont) {
            this.label = label;
            this.detailFont = detailFont;
            this.Font = font;
            SetStyle(ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }
        protected override void OnPaint(PaintEventArgs e) {
            Graphics g = e.Graphics;
            float unit = g.DpiX / 96f;
            int d = (int)(22 * unit), x = (int)(1 * unit), y = (int)(2 * unit);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            Color accent = State == 3 ? DemoWindow.Rust : DemoWindow.Green;
            if (!Last) using (Pen pen = new Pen(DemoWindow.Line, unit))
                g.DrawLine(pen, x + d / 2, y + d + 3 * unit, x + d / 2, Height);
            using (var brush = new SolidBrush(State == 2 ? accent : DemoWindow.Paper))
                g.FillEllipse(brush, x, y, d, d);
            using (Pen pen = new Pen(State == 0 ? DemoWindow.Line : accent, 1.4f * unit))
                g.DrawEllipse(pen, x, y, d, d);
            if (State == 2 || State == 3) {
                using (Pen pen = new Pen(State == 2 ? Color.White : accent, 1.65f * unit)) {
                    if (State == 2) g.DrawLines(pen, new[] {
                        new PointF(x + d * .24f, y + d * .5f), new PointF(x + d * .43f, y + d * .68f),
                        new PointF(x + d * .77f, y + d * .31f) });
                    else {
                        g.DrawLine(pen, x + d * .33f, y + d * .33f, x + d * .67f, y + d * .67f);
                        g.DrawLine(pen, x + d * .67f, y + d * .33f, x + d * .33f, y + d * .67f);
                    }
                }
            } else if (State == 1) {
                using (var brush = new SolidBrush(accent)) g.FillEllipse(brush, x + d * .30f, y + d * .30f, d * .4f, d * .4f);
            }
            int left = (int)(39 * unit);
            var flags = TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis | TextFormatFlags.SingleLine;
            TextRenderer.DrawText(g, label, Font, new Rectangle(left, 0, Width - left, (int)(26 * unit)),
                State == 3 ? accent : DemoWindow.Ink, flags);
            TextRenderer.DrawText(g, Detail, detailFont, new Rectangle(left, (int)(27 * unit), Width - left,
                (int)(25 * unit)), DemoWindow.Muted, flags);
            AccessibleName = label + "，" + Detail;
        }
    }

    sealed class DemoWindow : Form {
        internal static readonly Color Paper = Color.FromArgb(250, 249, 243), Ink = Color.FromArgb(35, 56, 46),
            Green = Color.FromArgb(37, 91, 69), Muted = Color.FromArgb(87, 105, 90), Line = Color.FromArgb(195, 207, 191),
            Wash = Color.FromArgb(232, 237, 226), Rust = Color.FromArgb(155, 66, 43);
        readonly string release;
        readonly Label header = new Label(), heading = new Label(), summary = new Label(), foot = new Label();
        readonly Illustration art = new Illustration();
        readonly ActionButton enter = new ActionButton(true), deny = new ActionButton(false);
        readonly Step[] steps;
        readonly List<Font> fonts = new List<Font>();
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        readonly Timer timer = new Timer();
        readonly float scale;
        Process process;
        string session, nickname;
        int rows;
        bool closing, clean, terminal, cancelRequested;

        Font Face(float size, FontStyle style = FontStyle.Regular) {
            var font = new Font("Microsoft YaHei UI", size, style);
            fonts.Add(font);
            return font;
        }
        void LabelStyle(Label control, Font font, Color color) {
            control.Font = font; control.ForeColor = color; control.BackColor = Paper;
            control.UseMnemonic = false; control.AutoEllipsis = true;
        }
        public DemoWindow(string release) {
            this.release = release;
            using (Graphics g = CreateGraphics()) scale = g.DpiX / 96f;
            Text = "区服登录实验 · OF Launcher";
            BackColor = Paper;
            AutoScaleMode = AutoScaleMode.None;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = false;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            ClientSize = new Size(Px(874), Px(542));
            LabelStyle(header, Face(10, FontStyle.Bold), Green);
            LabelStyle(heading, Face(26, FontStyle.Bold), Ink);
            LabelStyle(summary, Face(10.5f), Muted);
            LabelStyle(foot, Face(9), Muted);
            header.Text = "OF Launcher   /   区服登录实验";
            heading.Text = "进入本地区服";
            summary.Text = "使用独立测试角色，体验从领取游戏票据到进入场景的全过程。";
            Font stepFont = Face(12, FontStyle.Bold), detail = Face(9.5f);
            steps = new[] { new Step("连接本机区服", stepFont, detail), new Step("验证游戏票据", stepFont, detail),
                new Step("进入首场景", stepFont, detail) { Last = true } };
            enter.Text = "登录并进入"; deny.Text = "测试无效票据";
            enter.Font = deny.Font = Face(10.5f, FontStyle.Bold);
            enter.Click += delegate { Start(false); };
            deny.Click += delegate { Start(true); };
            Controls.AddRange(new Control[] {art, header, heading, summary, steps[0], steps[1], steps[2], enter, deny, foot});
            int left = 390, width = 445;
            Place(art, 0, 0, 350, 542);
            Place(header, left, 37, width, 25); Place(heading, left - 2, 82, width, 58);
            Place(summary, left, 145, width, 49);
            for (int i = 0; i < steps.Length; ++i) Place(steps[i], left, 208 + i * 65, width, 65);
            Place(enter, left, 433, 210, 46); Place(deny, left + 221, 433, 194, 46);
            Place(foot, left + 1, 494, width, 37);
            ResetSteps();
            foot.Text = "仅连接本机 · 使用临时数据库";
            AcceptButton = enter;
            timer.Interval = 180;
            timer.Tick += delegate { Poll(); };
            FormClosing += OnClosing;
        }
        int Px(int number) { return (int)Math.Round(number * scale); }
        void Place(Control c, int x, int y, int w, int h) { c.SetBounds(Px(x), Px(y), Px(w), Px(h)); }
        void SetStep(int n, int state, string detail) {
            steps[n].State = state; steps[n].Detail = detail; steps[n].Invalidate();
        }
        void ResetSteps() {
            SetStep(0, 0, "独立 Rust 区服与 PostgreSQL");
            SetStep(1, 0, "由区服验证一次性票据");
            SetStep(2, 0, "等待角色与场景数据");
        }
        static string Arg(string value) {
            // All arguments are generated local paths without trailing separators, or numeric process IDs.
            return "\"" + value + "\"";
        }
        void Start(bool invalid) {
            if (process != null) return;
            try {
                string py = Path.Combine(release, "OverField-Server", "runtime-win64", "python.exe");
                if (!File.Exists(py) || !File.Exists(Path.Combine(release, "OFLauncher.exe")))
                    throw new IOException("请将实验程序放在完整 0.7.3 启动器旁，或用 --release 指定其目录。");
                session = Path.Combine(Path.GetTempPath(), "OFRealmDemo-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(session);
                foreach (string file in new[] {"session.py", "game_client.py"})
                    using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream(file))
                    using (Stream output = File.Create(Path.Combine(session, file))) input.CopyTo(output);
                string args = "-I -B " + Arg(Path.Combine(session, "session.py")) + " --release " + Arg(release) +
                    " --session " + Arg(session) + " --owner-pid " + Process.GetCurrentProcess().Id +
                    (invalid ? " --invalid-ticket" : "");
                var info = new ProcessStartInfo(py, args) { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = session };
                process = Process.Start(info);
                clean = false; terminal = false; cancelRequested = false; rows = 0; nickname = "";
                heading.ForeColor = Ink; heading.Text = invalid ? "测试无效票据" : "正在登录区服";
                summary.Text = invalid ? "本次将提交一张无效票据，观察区服是否拒绝入场。" : "正在准备这次独立的本地登录会话。";
                art.SetScene("", "", "", "", "");
                ResetSteps(); SetStep(0, 1, "正在启动本机服务…");
                enter.Text = "登录中…"; enter.Enabled = deny.Enabled = false;
                foot.Text = "首次启动需要初始化临时数据库。";
                timer.Start();
            } catch (Exception e) {
                if (session != null && process == null && Directory.Exists(session)) Directory.Delete(session, true);
                session = null;
                heading.Text = "无法开始实验"; heading.ForeColor = Rust; summary.Text = e.Message;
            }
        }
        static string Field(Dictionary<string, object> data, string key) {
            object value;
            return data.TryGetValue(key, out value) && value != null ? Convert.ToString(value) : "";
        }
        void Apply(Dictionary<string, object> data) {
            string stage = Field(data, "stage");
            switch (stage) {
            case "starting": break;
            case "realm":
                SetStep(0, 2, "Rust 区服已就绪 · 本机回环连接"); SetStep(1, 1, "正在准备独立测试账号…"); break;
            case "account":
            case "handoff":
                SetStep(1, 1, "正在通过启动器登录并提交票据…"); break;
            case "verified":
                SetStep(1, 2, "区服已接受一次性游戏票据"); SetStep(2, 1, "正在请求角色和场景…"); break;
            case "character":
                nickname = Field(data, "nickname");
                SetStep(2, 1, nickname.Length == 0 ? "区服已接受角色登录" : "角色 · " + nickname); break;
            case "scene":
                string scene = Field(data, "scene");
                if (Field(data, "nickname").Length != 0) nickname = Field(data, "nickname");
                terminal = true; heading.Text = "已进入首场景"; heading.ForeColor = Green;
                summary.Text = "区服已返回角色和首场景数据。";
                art.SetScene(scene, Field(data, "channel"), Field(data, "players"), Field(data, "x"), Field(data, "z"));
                SetStep(2, 2, nickname + "    /    场景编号 " + scene);
                foot.Text = "正在关闭本次临时区服…"; break;
            case "rejected":
                terminal = true; heading.Text = "票据已拒绝"; heading.ForeColor = Rust;
                summary.Text = "区服拒绝了这张无效票据，角色停在登录阶段。";
                SetStep(1, 3, "服务端已拒绝验票请求"); SetStep(2, 0, "未进入场景");
                foot.Text = "正在关闭本次临时区服…"; break;
            case "error":
                terminal = true; heading.Text = "实验未完成"; heading.ForeColor = Rust; summary.Text = Field(data, "message");
                for (int i = 0; i < steps.Length; ++i) if (steps[i].State == 1) SetStep(i, 3, "此阶段未完成");
                break;
            case "closed":
                object value;
                clean = data.TryGetValue("clean", out value) && value is bool && (bool)value;
                break;
            }
        }
        void ReadEvents() {
            string file = Path.Combine(session, "events.jsonl");
            if (!File.Exists(file)) return;
            using (FileStream stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(stream, Encoding.UTF8)) {
                if (stream.Length > 262144) throw new IOException("实验状态记录异常。");
                string data = reader.ReadToEnd();
                string[] lines = data.Split('\n');
                while (rows < lines.Length - 1) {
                    string line = lines[rows].Trim();
                    if (line.Length != 0) Apply(json.Deserialize<Dictionary<string, object>>(line));
                    ++rows;
                }
            }
        }
        void Poll() {
            if (process == null) return;
            bool done = process.HasExited;
            try { ReadEvents(); }
            catch (IOException e) { if (done) summary.Text = e.Message; }
            catch (ArgumentException) { summary.Text = "无法读取实验状态记录。"; RequestCancel(); }
            if (!done) return;
            timer.Stop();
            process.Dispose(); process = null;
            if (!terminal) {
                heading.Text = "实验未完成"; heading.ForeColor = Rust;
                if (!cancelRequested) summary.Text = "没有收到区服首场景或拒票回执。";
            }
            if (clean) {
                try { Directory.Delete(session, true); }
                catch (IOException) { clean = false; }
                catch (UnauthorizedAccessException) { clean = false; }
            }
            foot.Text = clean ? "本次临时区服与数据库已释放。" : "临时环境待清理：" + session;
            session = null;
            enter.Text = "再次登录"; enter.Enabled = deny.Enabled = true;
            if (closing) Close();
        }
        void RequestCancel() {
            if (!cancelRequested && session != null) {
                try { File.WriteAllText(Path.Combine(session, "cancel"), ""); cancelRequested = true; }
                catch (IOException) { }
            }
        }
        void OnClosing(object sender, FormClosingEventArgs e) {
            if (process == null) return;
            e.Cancel = true; closing = true; RequestCancel();
            foot.Text = "正在关闭临时区服，完成后窗口会自动关闭。";
        }
        protected override void Dispose(bool disposing) {
            if (disposing) { timer.Dispose(); foreach (Font font in fonts) font.Dispose(); }
            base.Dispose(disposing);
        }
    }
}
