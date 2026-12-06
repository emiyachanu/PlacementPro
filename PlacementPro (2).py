import tkinter as tk
from tkinter import ttk, messagebox
import sqlite3
import hashlib
import os
import re
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "placement_system.db")


#DATABASE 
def get_connection():
    return sqlite3.connect(DB_NAME)

def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return salt.hex(), digest.hex()

def verify_password(password, salt_hex, hash_hex):
    salt = bytes.fromhex(salt_hex)
    _, calculated = hash_password(password, salt)
    return calculated == hash_hex

def initialize_database():
    with get_connection() as con:
        cur = con.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('student','admin'))
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS students(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER UNIQUE,
                full_name TEXT NOT NULL,
                email TEXT,
                branch TEXT,
                cgpa REAL,
                backlogs INTEGER DEFAULT 0,
                skills TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)
        cur.execute("PRAGMA table_info(students)")
        existing_columns = {row[1] for row in cur.fetchall()}
        if "user_id" not in existing_columns:
            cur.execute("ALTER TABLE students ADD COLUMN user_id INTEGER")
            cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_students_user_id ON students(user_id)""")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS companies(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                min_cgpa REAL NOT NULL DEFAULT 0,
                max_backlogs INTEGER NOT NULL DEFAULT 0,
                branch TEXT NOT NULL DEFAULT 'All',
                required_skills TEXT NOT NULL DEFAULT '',
                description TEXT DEFAULT ''
            )
        """)
        # Migrate an older companies table instead of failing when the app is updated.
        # CREATE TABLE IF NOT EXISTS does not add columns to an existing table.
        cur.execute("PRAGMA table_info(companies)")
        existing_company_columns = {row[1] for row in cur.fetchall()}
        company_migrations = {
            "role": "TEXT NOT NULL DEFAULT 'General Role'",
            "min_cgpa": "REAL NOT NULL DEFAULT 0",
            "max_backlogs": "INTEGER NOT NULL DEFAULT 0",
            "branch": "TEXT NOT NULL DEFAULT 'All'",
            "required_skills": "TEXT NOT NULL DEFAULT ''",
            "description": "TEXT DEFAULT ''"
        }
        for column_name, column_definition in company_migrations.items():
            if column_name not in existing_company_columns:
                cur.execute(f"ALTER TABLE companies ADD COLUMN {column_name} {column_definition}")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS analyses(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER,
                company_id INTEGER,
                eligible INTEGER,
                match_score REAL,
                missing_skills TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(student_id) REFERENCES students(id),
                FOREIGN KEY(company_id) REFERENCES companies(id)
            )
        """)
        # Create a first-run administrator account.
        cur.execute("SELECT id FROM users WHERE username='admin'")
        if not cur.fetchone():
            salt, digest = hash_password("Admin@123")
            cur.execute(
                "INSERT INTO users(username,salt,password_hash,role) VALUES(?,?,?,'admin')",
                ("admin", salt, digest)
            )


        cur.execute("SELECT COUNT(*) FROM companies")
        if cur.fetchone()[0] == 0:
            demo_companies = [
                ("Company 1", "Python Developer", 7.0, 1, "BCA",
                 "Python, SQL, Git, Problem Solving",
                 "Entry-level Python development opportunity."),
                ("Company 2", "Data Analyst", 6.5, 0, "All",
                 "Python, Excel, SQL, Pandas, Data Visualization",
                 "Work with datasets, reports and dashboards."),
                ("Company 3", "Junior Web Developer", 6.0, 2, "All",
                 "HTML, CSS, JavaScript, Python",
                 "Build and maintain beginner-friendly web applications."),
                ("Company 4", "Software Trainee", 7.5, 0, "BCA",
                 "Python, OOP, DBMS, Communication",
                 "Graduate trainee role with software fundamentals.")
            ]
            cur.executemany("""
                INSERT INTO companies(name,role,min_cgpa,max_backlogs,branch,required_skills,description)
                VALUES(?,?,?,?,?,?,?)
            """, demo_companies)
            


# HELPERS: NLP-BASED SKILL MATCHING
def clean_tokens(text):
    """Convert a skills string into simple lowercase keywords."""
    return set(re.findall(r"[a-zA-Z0-9+#.]+", (text or "").lower()))


def skill_match(student_skills, required_skills):
    """Compare skill text using TF-IDF and cosine similarity.

    TF-IDF gives more weight to useful terms in the two skill lists, and
    cosine similarity calculates how close the two text representations are.
    The missing-skill list is based on exact keywords so students can see
    which listed requirements they have not entered in their profile.
    """
    student_text = (student_skills or "").strip()
    required_text = (required_skills or "").strip()

    student_words = clean_tokens(student_text)
    required_words = clean_tokens(required_text)
    if not required_words or not student_words:
        return 0.0, sorted(required_words)

    # Convert both pieces of text into TF-IDF numerical vectors.
    vectorizer = TfidfVectorizer(
        lowercase=True,
        token_pattern=r"(?u)[A-Za-z][A-Za-z0-9+#.]*",
        ngram_range=(1, 2)
    )
    tfidf_matrix = vectorizer.fit_transform([student_text, required_text])

    # Cosine similarity is between 0 and 1; convert it to a percentage.
    similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
    score = round(float(similarity) * 100, 1)

    # Keep the improvement suggestions easy to understand.
    missing = sorted(required_words - student_words)
    return score, missing


def eligible_for(student, company):
    reasons = []
    if student["cgpa"] < company["min_cgpa"]:
        reasons.append(f"CGPA must be at least {company['min_cgpa']:.1f}.")
    if student["backlogs"] > company["max_backlogs"]:
        reasons.append(f"Maximum allowed backlogs: {company['max_backlogs']}.")
    if company["branch"].lower() != "all" and student["branch"].lower() != company["branch"].lower():
        reasons.append(f"Eligible branch: {company['branch']}.")
    return len(reasons) == 0, reasons


#APPLICATION

class PlacementApp(tk.Tk):
    def __init__(self):
        super().__init__()
        initialize_database()
        self.title("PlacementPro | Placement Eligibility System")
        self.geometry("1180x760")
        self.minsize(900, 620)
        self.configure(bg="#F4F6FB")

        self.current_user = None
        self.current_student = None
        self.selected_company = None

        self.colors = {
            "navy": "#131B2B",
            "blue": "#3157D5",
            "blue_dark": "#1D2940",
            "bg": "#FAF9F6",
            "white": "#FFFFFF",
            "text": "#172033",
            "muted": "#667085",
            "line": "#E5E9F2",
            "green": "#16845B",
            "red": "#C43D4B",
            "pale_blue": "#EAF0FF"
        }
        self.setup_styles()
        self.show_login()

    def setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TEntry", padding=9, font=("Segoe UI", 10))
        style.configure("TCombobox", padding=8, font=("Segoe UI", 10))
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"),
                        padding=(16, 10), background=self.colors["navy"], foreground="white")
        style.map("Primary.TButton", background=[("active", self.colors["blue_dark"])])
        style.configure("Secondary.TButton", font=("Segoe UI", 10),
                        padding=(14, 9), background="#E9EDFA", foreground=self.colors["navy"])
        style.configure("Treeview", rowheight=30, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def clear(self):
        for child in self.winfo_children():
            child.destroy()

    def page_base(self, title, subtitle="", active="Home"):
        self.clear()
        shell = tk.Frame(self, bg=self.colors["bg"])
        shell.pack(fill="both", expand=True)

        sidebar = tk.Frame(shell, bg=self.colors["navy"], width=225)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(sidebar, text="PLACEMENTPRO", bg=self.colors["navy"], fg="white",
                 font=("Segoe UI", 17, "bold")).pack(anchor="w", padx=22, pady=(28, 5))
        tk.Label(sidebar, text="PLACEMENT PORTAL", bg=self.colors["navy"], fg="#AAB9E8",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=24, pady=(0, 32))

        nav_items = [
            ("Home", self.show_home),
            ("Placement Eligibility", self.show_companies),
            ("My Profile", self.show_student_details)
        ]
        if self.current_user and self.current_user["role"] == "admin":
            nav_items = [("Home", self.show_home), ("Companies", self.show_companies),
                         ("Add Company", self.show_add_company), ("Students", self.show_students)]
        for label, command in nav_items:
            is_active = label == active
            tk.Button(sidebar, text="   " + label, command=command, anchor="w",
                      relief="flat", bd=0, cursor="hand2",
                      bg="#2B3D70" if is_active else self.colors["navy"],
                      fg="white" if is_active else "#C8D2EE",
                      activebackground="#2B3D70", activeforeground="white",
                      font=("Segoe UI", 10, "bold" if is_active else "normal"),
                      padx=12, pady=13).pack(fill="x", padx=12, pady=3)

        tk.Frame(sidebar, bg="#344477", height=1).pack(fill="x", padx=18, pady=18)
        tk.Button(sidebar, text="↪   Log out", command=self.logout, anchor="w",
                  relief="flat", bd=0, cursor="hand2", bg=self.colors["navy"],
                  fg="#D5DDF3", activebackground=self.colors["navy"],
                  font=("Segoe UI", 10), padx=24, pady=12).pack(side="bottom", fill="x", pady=15)

        content = tk.Frame(shell, bg=self.colors["bg"])
        content.pack(side="left", fill="both", expand=True)
        # Slightly taller header so the page title and subtitle are never clipped.
        top = tk.Frame(content, bg=self.colors["white"], height=108)
        top.pack(fill="x")
        top.pack_propagate(False)
        left = tk.Frame(top, bg=self.colors["white"])
        left.pack(side="left", padx=30, pady=(18, 12))
        tk.Label(left, text=title, bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 19, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(left, text=subtitle, bg="white", fg=self.colors["muted"],
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))
        who = self.current_user["username"] if self.current_user else ""
        tk.Label(top, text=f"{who}  •  {self.current_user['role'].title()}",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 9)).pack(side="right", padx=30)
        body = tk.Frame(content, bg=self.colors["bg"])
        body.pack(fill="both", expand=True, padx=30, pady=25)
        return body

    def card(self, parent, padx=20, pady=18):
        return tk.Frame(parent, bg="white", highlightbackground=self.colors["line"],
                        highlightthickness=1, padx=padx, pady=pady)

    def heading(self, parent, text, size=13):
        tk.Label(parent, text=text, bg="white", fg=self.colors["text"],
                 font=("Segoe UI", size, "bold")).pack(anchor="w")

    def field(self, parent, label, variable=None, width=40, show=None):
        tk.Label(parent, text=label, bg="white", fg=self.colors["muted"],
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(12, 5))
        entry = ttk.Entry(parent, textvariable=variable, width=width, show=show)
        entry.pack(fill="x")
        return entry

    def show_login(self):
        self.current_user = None
        self.current_student = None
        self.clear()
        outer = tk.Frame(self, bg="#EEF2FF")
        outer.pack(fill="both", expand=True)
        left = tk.Frame(outer, bg=self.colors["navy"], width=420)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="       🎓", bg=self.colors["navy"], fg="#91A8FF",
                 font=("Segoe UI", 44)).pack(anchor="w", padx=38, pady=(85, 5))
        tk.Label(left, text="Your next opportunity\nstarts here.", bg=self.colors["navy"],
                 fg="white", justify="left", wraplength=335, font=("Segoe UI", 23, "bold")).pack(anchor="w", padx=38)
        tk.Label(left, text="Check placement eligibility. Discover roles.\nUnderstand the skills you can improve.",
                 bg=self.colors["navy"], fg="#C6D1F2", justify="left",
                 font=("Segoe UI", 10), pady=18, wraplength=335).pack(anchor="w", padx=38)
        tk.Label(left, text="PlacementPRO  •  PLACEMENT PORTAL", bg=self.colors["navy"],
                 fg="#91A3D5", font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=38, pady=(48, 0))

        right = tk.Frame(outer, bg="#EEF2FF")
        right.pack(side="left", fill="both", expand=True)
        panel = tk.Frame(right, bg="white", padx=32, pady=30,
                         highlightbackground=self.colors["line"], highlightthickness=1)
        panel.place(relx=0.5, rely=0.5, anchor="center", width=440)
        tk.Label(panel, text="Welcome back", bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 20, "bold")).pack(anchor="w")
        tk.Label(panel, text="Sign in to continue to your placement portal.",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 9), wraplength=350, justify="left").pack(anchor="w", pady=(5, 22))
        username = tk.StringVar()
        password = tk.StringVar()
        self.field(panel, "USERNAME", username)
        self.field(panel, "PASSWORD", password, show="•")
        def login(event=None):
            name, pwd = username.get().strip(), password.get()
            if not name or not pwd:
                messagebox.showwarning("Missing details", "Enter both username and password.")
                return

            try:
                with get_connection() as con:
                    row = con.execute(
                        "SELECT id,username,salt,password_hash,role FROM users WHERE username=?",
                        (name,)
                    ).fetchone()

                if row is None:
                    messagebox.showerror(
                        "Account not found",
                        "Please create the student account."
                    )
                    return

                if not verify_password(pwd, row[2], row[3]):
                    messagebox.showerror("Login failed", "Incorrect password. Please try again.")
                    return

                self.current_user = {"id": row[0], "username": row[1], "role": row[4]}
                self.load_current_student()
                self.show_home()
                self.update_idletasks()

            except Exception as error:
                messagebox.showerror(
                    "Login error",
                    f"PlacementPro could not complete the login:\n{error}"
                )
        ttk.Button(panel, text="LOG IN", style="Primary.TButton", command=login).pack(fill="x", pady=(22, 12))
        tk.Button(panel, text="Create a student account", command=self.show_register,
                  bg="white", fg=self.colors["navy"], relief="flat", cursor="hand2",
                  font=("Segoe UI", 9, "bold")).pack()
        tk.Label(panel, text="PlacementPro  |  since 2026",
                 bg="white", fg="#98A2B3", font=("Segoe UI", 8), wraplength=350, justify="center").pack(pady=(20, 0))
        password_entry = panel.winfo_children()[-4] if len(panel.winfo_children()) >= 4 else None
        self.bind("<Return>", login)

    def show_register(self):
        self.clear()
        bg = tk.Frame(self, bg=self.colors["bg"])
        bg.pack(fill="both", expand=True)
        panel = self.card(bg, 35, 28)
        panel.place(relx=.5, rely=.5, anchor="center", width=470)
        tk.Label(panel, text="Create your student account", bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 20, "bold")).pack(anchor="w")
        tk.Label(panel, text="Register to check placement opportunities.",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 12))
        username, password, confirm = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.field(panel, "USERNAME", username)
        self.field(panel, "PASSWORD (minimum 6 characters)", password, show="•")
        self.field(panel, "CONFIRM PASSWORD", confirm, show="•")
        def register():
            u, p = username.get().strip(), password.get()
            if not u or not p:
                messagebox.showwarning("Missing details", "Please complete all fields.")
                return
            if len(p) < 6:
                messagebox.showwarning("Weak password", "Use at least 6 characters.")
                return
            if p != confirm.get():
                messagebox.showerror("Password mismatch", "The passwords do not match.")
                return
            salt, digest = hash_password(p)
            try:
                with get_connection() as con:
                    con.execute("INSERT INTO users(username,salt,password_hash,role) VALUES(?,?,?,'student')",
                                (u, salt, digest))
                messagebox.showinfo("Account created", "Your account has been created. Please log in.")
                self.show_login()
            except sqlite3.IntegrityError:
                messagebox.showerror("Username unavailable", "That username is already in use.")
        ttk.Button(panel, text="CREATE ACCOUNT", style="Primary.TButton", command=register).pack(fill="x", pady=(22, 8))
        ttk.Button(panel, text="Back to login", style="Secondary.TButton", command=self.show_login).pack(fill="x")

    def load_current_student(self):
        if not self.current_user or self.current_user["role"] != "student":
            self.current_student = None
            return
        with get_connection() as con:
            row = con.execute("SELECT id,user_id,full_name,email,branch,cgpa,backlogs,skills FROM students WHERE user_id=?",
                              (self.current_user["id"],)).fetchone()
        self.current_student = self.student_dict(row) if row else None

    @staticmethod
    def student_dict(row):
        if not row:
            return None
        keys = ["id", "user_id", "full_name", "email", "branch", "cgpa", "backlogs", "skills"]
        return dict(zip(keys, row))

    @staticmethod
    def company_dict(row):
        keys = ["id", "name", "role", "min_cgpa", "max_backlogs", "branch", "required_skills", "description"]
        return dict(zip(keys, row))

    def logout(self):
        self.unbind("<Return>")
        self.show_login()

    def show_home(self):
        body = self.page_base("Home", "Your placement journey, organised step by step.", "Home")
        if self.current_user["role"] == "admin":
            self.heading(body, "Administrator workspace", 16)
            tk.Label(body, text="Manage the opportunities available to students and review registered profiles.",
                     bg=self.colors["bg"], fg=self.colors["muted"], font=("Segoe UI", 10)).pack(anchor="w", pady=(5, 20))
            cards = [("COMPANIES", self.count_rows("companies"), self.show_companies),
                     ("STUDENTS", self.count_rows("students"), self.show_students)]
            row = tk.Frame(body, bg=self.colors["bg"])
            row.pack(fill="x")
            for title, count, command in cards:
                c = self.card(row, 22, 22)
                c.pack(side="left", fill="x", expand=True, padx=(0, 15))
                tk.Label(c, text=title, bg="white", fg=self.colors["muted"],
                         font=("Segoe UI", 9, "bold")).pack(anchor="w")
                tk.Label(c, text=str(count), bg="white", fg=self.colors["navy"],
                         font=("Segoe UI", 28, "bold")).pack(anchor="w", pady=5)
                ttk.Button(c, text="Open", style="Secondary.TButton", command=command).pack(anchor="w")
            return

        name = self.current_student["full_name"] if self.current_student else self.current_user["username"]
        tk.Label(body, text=f"Hello, {name} 👋", bg=self.colors["bg"], fg=self.colors["text"],
                 font=("Segoe UI", 23, "bold")).pack(anchor="w")
        tk.Label(body, text="Take the next step towards your placement goals.",
                 bg=self.colors["bg"], fg=self.colors["muted"], font=("Segoe UI", 10)).pack(anchor="w", pady=(5, 22))

        hero = tk.Frame(body, bg=self.colors["navy"], padx=28, pady=26)
        hero.pack(fill="x", pady=(0, 22))
        tk.Label(hero, text="FIND THE RIGHT PLACEMENT OPPORTUNITY",
                 bg=self.colors["navy"], fg="#AFC2FF", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(hero, text="Check your eligibility.\nKnow where you stand.",
                 bg=self.colors["navy"], fg="white", font=("Segoe UI", 23, "bold"),
                 justify="left").pack(anchor="w", pady=(8, 12))
        tk.Label(hero, text="Explore companies, enter your academic details and get a skill-match analysis.",
                 bg=self.colors["navy"], fg="#D5DDF3", font=("Segoe UI", 10)).pack(anchor="w", pady=(0, 16))
        ttk.Button(hero, text="CHECK PLACEMENT ELIGIBILITY  →", style="Primary.TButton",
                   command=self.show_companies).pack(anchor="w")

        lower = tk.Frame(body, bg=self.colors["bg"])
        lower.pack(fill="both", expand=True)
        about = self.card(lower, 22, 18)
        about.pack(side="left", fill="both", expand=True, padx=(0, 12))
        self.heading(about, "About this application")
        tk.Label(about, text="PlacementPro helps students understand company-specific placement criteria and compare their skills with job requirements.",
                 bg="white", fg=self.colors["muted"], justify="left", wraplength=390,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(10, 0))
        steps = self.card(lower, 22, 18)
        steps.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.heading(steps, "How it works")
        for number, text in [("01", "Choose a company"), ("02", "Enter your details"), ("03", "View your analysis")]:
            line = tk.Frame(steps, bg="white")
            line.pack(fill="x", pady=(10, 0))
            tk.Label(line, text=number, bg=self.colors["pale_blue"], fg=self.colors["blue"],
                     font=("Segoe UI", 9, "bold"), padx=9, pady=5).pack(side="left")
            tk.Label(line, text=text, bg="white", fg=self.colors["text"],
                     font=("Segoe UI", 9)).pack(side="left", padx=10)

    def count_rows(self, table):
        with get_connection() as con:
            return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def show_companies(self):
        body = self.page_base("Placement Eligibility", "Select a company to review its criteria and continue.", "Placement Eligibility" if self.current_user["role"] == "student" else "Companies")
        with get_connection() as con:
            rows = con.execute("SELECT id,name,role,min_cgpa,max_backlogs,branch,required_skills,description FROM companies ORDER BY name").fetchall()
        if not rows:
            tk.Label(body, text="No companies have been added yet.", bg=self.colors["bg"],
                     fg=self.colors["muted"], font=("Segoe UI", 12)).pack(anchor="w")
            return
        canvas = tk.Canvas(body, bg=self.colors["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        listing = tk.Frame(canvas, bg=self.colors["bg"])
        listing.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=listing, anchor="nw", width=820)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        for row in rows:
            company = self.company_dict(row)
            card = self.card(listing, 20, 16)
            card.pack(fill="x", pady=(0, 13), padx=(0, 12))
            top = tk.Frame(card, bg="white")
            top.pack(fill="x")
            tk.Label(top, text=company["name"], bg="white", fg=self.colors["text"],
                     font=("Segoe UI", 14, "bold")).pack(side="left")
            tk.Label(top, text=company["role"], bg=self.colors["pale_blue"], fg=self.colors["blue"],
                     font=("Segoe UI", 9, "bold"), padx=10, pady=5).pack(side="right")
            tk.Label(card, text=company["description"] or "Placement opportunity",
                     bg="white", fg=self.colors["muted"], font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 10))
            details = f"Minimum CGPA: {company['min_cgpa']:.1f}     Maximum backlogs: {company['max_backlogs']}     Branch: {company['branch']}"
            tk.Label(card, text=details, bg="white", fg=self.colors["text"],
                     font=("Segoe UI", 9)).pack(anchor="w")
            tk.Label(card, text="Required skills: " + company["required_skills"],
                     bg="white", fg=self.colors["muted"], font=("Segoe UI", 9),
                     wraplength=750, justify="left").pack(anchor="w", pady=(7, 12))
            if self.current_user["role"] == "student":
                ttk.Button(card, text="Check my eligibility  →", style="Primary.TButton",
                           command=lambda c=company: self.select_company(c)).pack(anchor="e")
            else:
                ttk.Button(card, text="View company", style="Secondary.TButton",
                           command=lambda c=company: self.admin_company_info(c)).pack(anchor="e")

    def select_company(self, company):
        self.selected_company = company
        self.show_student_details()

    def show_student_details(self):
        if self.current_user["role"] == "admin":
            self.show_companies()
            return
        body = self.page_base("Student Details", "Enter your academic information for the selected placement.", "My Profile")
        if not self.selected_company:
            tk.Label(body, text="Choose a company first from Placement Eligibility.",
                     bg=self.colors["bg"], fg=self.colors["muted"], font=("Segoe UI", 11)).pack(anchor="w")
            ttk.Button(body, text="Browse companies", style="Primary.TButton",
                       command=self.show_companies).pack(anchor="w", pady=15)
            return
        company = self.selected_company
        card = self.card(body, 25, 22)
        card.pack(fill="x", anchor="n")
        self.heading(card, f"Application for {company['name']} — {company['role']}", 14)
        tk.Label(card, text=f"Criteria: CGPA ≥ {company['min_cgpa']:.1f}  •  Backlogs ≤ {company['max_backlogs']}  •  Branch: {company['branch']}",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 9)).pack(anchor="w", pady=(5, 12))

        old = self.current_student or {}
        name, email = tk.StringVar(value=old.get("full_name", "")), tk.StringVar(value=old.get("email", ""))
        branch = tk.StringVar(value=old.get("branch", "BCA"))
        cgpa = tk.StringVar(value=str(old.get("cgpa", "")) if old.get("cgpa") is not None else "")
        backlogs = tk.StringVar(value=str(old.get("backlogs", 0)))
        skills = tk.StringVar(value=old.get("skills", ""))
        grid = tk.Frame(card, bg="white")
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        def add_field(label, var, r, c, values=None):
            cell = tk.Frame(grid, bg="white")
            cell.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 15, 0), pady=5)
            tk.Label(cell, text=label, bg="white", fg=self.colors["muted"],
                     font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(7, 4))
            if values:
                widget = ttk.Combobox(cell, textvariable=var, values=values, state="readonly")
            else:
                widget = ttk.Entry(cell, textvariable=var)
            widget.pack(fill="x")
        add_field("FULL NAME", name, 0, 0)
        add_field("EMAIL ADDRESS", email, 0, 1)
        add_field("BRANCH", branch, 1, 0, ["BCA", "BSc CS", "BCom", "BBA", "BE", "BTech", "Other"])
        add_field("CGPA (out of 10)", cgpa, 1, 1)
        add_field("NUMBER OF ACTIVE BACKLOGS", backlogs, 2, 0)
        add_field("SKILLS (comma-separated)", skills, 2, 1)
        tk.Label(card, text="Example: Python, SQL, HTML, Communication, Excel",
                 bg="white", fg="#98A2B3", font=("Segoe UI", 8)).pack(anchor="w", pady=(5, 0))

        def analyse():
            try:
                cgpa_value = float(cgpa.get())
                backlog_value = int(backlogs.get())
                if not name.get().strip() or not email.get().strip() or not branch.get().strip():
                    raise ValueError("Please complete your name, email and branch.")
                if not 0 <= cgpa_value <= 10:
                    raise ValueError("CGPA must be between 0 and 10.")
                if backlog_value < 0:
                    raise ValueError("Backlogs cannot be negative.")
                if not skills.get().strip():
                    raise ValueError("Please enter at least one skill.")
            except ValueError as error:
                messagebox.showerror("Check your details", str(error))
                return

            with get_connection() as con:
                if self.current_student:
                    con.execute("""UPDATE students SET full_name=?,email=?,branch=?,cgpa=?,backlogs=?,skills=?
                                   WHERE user_id=?""",
                                (name.get().strip(), email.get().strip(), branch.get(),
                                 cgpa_value, backlog_value, skills.get().strip(), self.current_user["id"]))
                else:
                    con.execute("""INSERT INTO students(user_id,full_name,email,branch,cgpa,backlogs,skills)
                                   VALUES(?,?,?,?,?,?,?)""",
                                (self.current_user["id"], name.get().strip(), email.get().strip(),
                                 branch.get(), cgpa_value, backlog_value, skills.get().strip()))
            self.load_current_student()
            self.show_analysis()

        ttk.Button(card, text="SUBMIT DETAILS & VIEW ANALYSIS  →",
                   style="Primary.TButton", command=analyse).pack(anchor="e", pady=(22, 0))

    def show_analysis(self):
        student = self.current_student
        company = self.selected_company
        if not student or not company:
            self.show_companies()
            return
        eligible, reasons = eligible_for(student, company)
        score, missing = skill_match(student["skills"], company["required_skills"])
        with get_connection() as con:
            con.execute("""INSERT INTO analyses(student_id,company_id,eligible,match_score,missing_skills)
                           VALUES(?,?,?,?,?)""",
                        (student["id"], company["id"], int(eligible), score, ", ".join(missing)))

        body = self.page_base("Your Analysis", "A clear breakdown of your eligibility and skill match.", "Placement Eligibility")
        status_color = self.colors["green"] if eligible else self.colors["red"]
        status_text = "ELIGIBLE" if eligible else "NOT ELIGIBLE YET"
        status = tk.Frame(body, bg=status_color, padx=22, pady=18)
        status.pack(fill="x", pady=(0, 18))
        tk.Label(status, text="PLACEMENT ELIGIBILITY RESULT", bg=status_color,
                 fg="#E8FFF5" if eligible else "#FFECEE", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(status, text=status_text, bg=status_color, fg="white",
                 font=("Segoe UI", 23, "bold")).pack(anchor="w", pady=(4, 0))
        tk.Label(status, text=f"{company['name']}  •  {company['role']}",
                 bg=status_color, fg="white", font=("Segoe UI", 10)).pack(anchor="w", pady=(3, 0))

        score_card = self.card(body, 22, 18)
        score_card.pack(fill="x", pady=(0, 15))
        tk.Label(score_card, text="AI / NLP SKILL MATCH SCORE", bg="white", fg=self.colors["muted"],
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(score_card, text=f"{score:.1f}%", bg="white", fg=self.colors["navy"],
                 font=("Segoe UI", 31, "bold")).pack(anchor="w", pady=(2, 0))
        tk.Label(score_card, text="Calculated with TF-IDF and cosine similarity to compare the wording of your skills with the company requirements. It is a text-similarity score",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 8),
                 wraplength=780, justify="left").pack(anchor="w", pady=(0, 8))
        bar_bg = tk.Frame(score_card, bg="#E9EDF5", height=11)
        bar_bg.pack(fill="x")
        bar_bg.pack_propagate(False)
        tk.Frame(bar_bg, bg=self.colors["blue"], width=int(7.5 * score), height=11).pack(side="left")

        columns = tk.Frame(body, bg=self.colors["bg"])
        columns.pack(fill="both", expand=True)
        left = self.card(columns, 20, 17)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = self.card(columns, 20, 17)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.heading(left, "Eligibility checks")
        if eligible:
            tk.Label(left, text="✓ You meet the listed academic criteria.",
                     bg="white", fg=self.colors["green"], font=("Segoe UI", 10)).pack(anchor="w", pady=(12, 0))
        else:
            for reason in reasons:
                tk.Label(left, text="• " + reason, bg="white", fg=self.colors["red"],
                         font=("Segoe UI", 9), wraplength=340, justify="left").pack(anchor="w", pady=(10, 0))
        self.heading(right, "Improvement suggestions")
        if missing:
            tk.Label(right, text="Skills to work on:", bg="white", fg=self.colors["muted"],
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(10, 4))
            for skill in missing:
                tk.Label(right, text="＋  " + skill, bg="white", fg=self.colors["text"],
                         font=("Segoe UI", 9)).pack(anchor="w", pady=3)
        else:
            tk.Label(right, text="Your entered skills cover all listed skill keywords.",
                     bg="white", fg=self.colors["green"], font=("Segoe UI", 9),
                     wraplength=340, justify="left").pack(anchor="w", pady=(12, 0))
        tk.Label(right, text="Tip: practise these skills through small projects and practical exercises.",
                 bg="white", fg=self.colors["muted"], font=("Segoe UI", 8),
                 wraplength=340, justify="left").pack(anchor="w", pady=(12, 0))

        actions = tk.Frame(body, bg=self.colors["bg"])
        actions.pack(fill="x", pady=(15, 0))
        ttk.Button(actions, text="← Explore other companies", style="Secondary.TButton",
                   command=self.show_companies).pack(side="left")
        ttk.Button(actions, text="Edit my details", style="Primary.TButton",
                   command=self.show_student_details).pack(side="right")

    def show_add_company(self):
        if self.current_user["role"] != "admin":
            self.show_home()
            return
        body = self.page_base("Add Company", "Add a placement opportunity for students.", "Add Company")
        card = self.card(body, 25, 22)
        card.pack(fill="x", anchor="n")
        self.heading(card, "Company and job requirements", 14)
        name, role = tk.StringVar(), tk.StringVar()
        min_cgpa, max_backlogs = tk.StringVar(value="6.0"), tk.StringVar(value="0")
        branch, skills, desc = tk.StringVar(value="All"), tk.StringVar(), tk.StringVar()
        grid = tk.Frame(card, bg="white")
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1); grid.columnconfigure(1, weight=1)
        def f(label, var, r, c, values=None):
            cell = tk.Frame(grid, bg="white")
            cell.grid(row=r, column=c, sticky="ew", padx=(0, 14 if c == 0 else 0), pady=5)
            tk.Label(cell, text=label, bg="white", fg=self.colors["muted"],
                     font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(8, 4))
            w = ttk.Combobox(cell, textvariable=var, values=values, state="readonly") if values else ttk.Entry(cell, textvariable=var)
            w.pack(fill="x")
        f("COMPANY NAME", name, 0, 0); f("JOB ROLE", role, 0, 1)
        f("MINIMUM CGPA", min_cgpa, 1, 0); f("MAXIMUM BACKLOGS", max_backlogs, 1, 1)
        f("ELIGIBLE BRANCH", branch, 2, 0, ["All", "BCA", "BSc CS", "BCom", "BBA", "BE", "BTech", "Other"])
        f("REQUIRED SKILLS (comma-separated)", skills, 2, 1)
        f("SHORT DESCRIPTION", desc, 3, 0)
        def save():
            try:
                cg, bl = float(min_cgpa.get()), int(max_backlogs.get())
                if not name.get().strip() or not role.get().strip() or not skills.get().strip():
                    raise ValueError("Company name, job role and required skills are compulsory.")
                if not 0 <= cg <= 10 or bl < 0:
                    raise ValueError("Enter a valid CGPA (0–10) and backlog limit.")
            except ValueError as error:
                messagebox.showerror("Invalid details", str(error)); return
            with get_connection() as con:
                con.execute("""INSERT INTO companies(name,role,min_cgpa,max_backlogs,branch,required_skills,description)
                               VALUES(?,?,?,?,?,?,?)""",
                            (name.get().strip(), role.get().strip(), cg, bl, branch.get(),
                             skills.get().strip(), desc.get().strip()))
            messagebox.showinfo("Saved", "Company opportunity added successfully.")
            self.show_companies()
        ttk.Button(card, text="SAVE COMPANY", style="Primary.TButton", command=save).pack(anchor="e", pady=(20, 0))

    def admin_company_info(self, company):
        messagebox.showinfo(company["name"], f"Role: {company['role']}\nMinimum CGPA: {company['min_cgpa']}\nMaximum backlogs: {company['max_backlogs']}\nBranch: {company['branch']}\nRequired skills: {company['required_skills']}")

    def show_students(self):
        if self.current_user["role"] != "admin":
            self.show_home(); return
        body = self.page_base("Registered Students", "Student profiles created through the portal.", "Students")
        card = self.card(body, 15, 15)
        card.pack(fill="both", expand=True)
        cols = ("name", "email", "branch", "cgpa", "backlogs", "skills")
        tree = ttk.Treeview(card, columns=cols, show="headings")
        labels = {"name":"Student", "email":"Email", "branch":"Branch", "cgpa":"CGPA", "backlogs":"Backlogs", "skills":"Skills"}
        for col in cols:
            tree.heading(col, text=labels[col])
            tree.column(col, width=130 if col != "skills" else 220, anchor="w")
        tree.pack(fill="both", expand=True)
        with get_connection() as con:
            rows = con.execute("SELECT full_name,email,branch,cgpa,backlogs,skills FROM students ORDER BY full_name").fetchall()
        for row in rows:
            tree.insert("", "end", values=row)


if __name__ == "__main__":
    print("Starting Placement System...")
    app = PlacementApp()
    app.deiconify()
    app.lift()
    app.focus_force()
    app.mainloop()

