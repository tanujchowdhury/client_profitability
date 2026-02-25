import sys
import pandas as pd
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox

# -----------------------------
# Core processing (same logic as v1)
# -----------------------------
def normalize_cols(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [c.strip().replace(" ", "_") for c in df.columns]
    return df

def create_temp_cost_rates_template(df: pd.DataFrame, temp_dir: Path) -> Path:
    temp_path = temp_dir / "cost_rates.csv"
    employees = (
        df[["fname", "lname"]]
        .drop_duplicates()
        .sort_values(["fname", "lname"])
        .reset_index(drop=True)
    )
    employees["cost_rate"] = ""
    employees.to_csv(temp_path, index=False)
    return temp_path

def create_temp_client_information_template(df: pd.DataFrame, temp_dir: Path) -> Path:
    temp_path = temp_dir / "client_information.csv"

    jobcodes = (
        df[["jobcode_1"]]
        .dropna()
        .astype(str)
        .assign(jobcode_1=lambda x: x["jobcode_1"].str.strip())
    )
    jobcodes = jobcodes[jobcodes["jobcode_1"] != ""]

    client_info_template = (
        jobcodes.drop_duplicates()
        .sort_values("jobcode_1", key=lambda col: col.str.lower())
        .reset_index(drop=True)
    )

    client_info_template["client_name"] = ""  # fallback later: jobcode_1
    client_info_template["cp"] = ""           # fallback later: none/blank
    client_info_template["revenue"] = ""      # fallback later: 0

    client_info_template.to_csv(temp_path, index=False)
    return temp_path

def load_cost_rates(path: Path) -> pd.DataFrame:
    rates = pd.read_csv(path)
    rates = normalize_cols(rates)

    required = {"fname", "lname", "cost_rate"}
    missing = required - set(rates.columns)
    if missing:
        raise ValueError(f"cost_rates.csv missing columns: {sorted(missing)}. Found: {rates.columns.tolist()}")

    rates["fname"] = rates["fname"].astype(str).str.strip()
    rates["lname"] = rates["lname"].astype(str).str.strip()
    rates["cost_rate"] = pd.to_numeric(rates["cost_rate"], errors="coerce")
    return rates

def load_client_information(path: Path) -> pd.DataFrame:
    ci = pd.read_csv(path)
    ci = normalize_cols(ci)

    required = {"jobcode_1", "client_name", "cp", "revenue"}
    missing = required - set(ci.columns)
    if missing:
        raise ValueError(f"client_information.csv missing columns: {sorted(missing)}. Found: {ci.columns.tolist()}")

    ci["jobcode_1"] = ci["jobcode_1"].astype(str).str.strip()

    # fallbacks inside the client_information file itself
    ci["client_name"] = ci["client_name"].astype("string").fillna("").str.strip()
    ci.loc[ci["client_name"] == "", "client_name"] = ci["jobcode_1"]

    ci["cp"] = ci["cp"].astype("string").fillna("").str.strip()
    # IMPORTANT: you asked to allow blank; but for output fallback we’ll use 'none'
    ci.loc[ci["cp"] == "", "cp"] = "none"

    ci["revenue"] = ci["revenue"].astype(str).str.replace(",", "", regex=False)
    ci["revenue"] = pd.to_numeric(ci["revenue"], errors="coerce").fillna(0.0)

    return ci

def build_raw(df: pd.DataFrame, rates: pd.DataFrame, client_info: pd.DataFrame) -> pd.DataFrame:
    # clean base df join keys
    df["fname"] = df["fname"].astype(str).str.strip()
    df["lname"] = df["lname"].astype(str).str.strip()
    df["jobcode_1"] = df["jobcode_1"].astype(str).str.strip()

    raw = (
        df.merge(rates[["fname", "lname", "cost_rate"]], on=["fname", "lname"], how="left")
          .merge(client_info[["jobcode_1", "client_name", "cp", "revenue"]], on="jobcode_1", how="left")
    )

    # output fallbacks (your rules)
    raw["client_name"] = raw["client_name"].astype("string").fillna("").str.strip()
    raw.loc[raw["client_name"] == "", "client_name"] = raw["jobcode_1"]

    raw["cp"] = raw["cp"].astype("string").fillna("").str.strip()
    raw.loc[raw["cp"] == "", "cp"] = "none"

    raw["revenue"] = pd.to_numeric(raw["revenue"], errors="coerce").fillna(0.0)

    # -----------------------------
    # Derived fields (used everywhere)
    # -----------------------------
    raw["hours"] = pd.to_numeric(raw["hours"], errors="coerce").fillna(0.0)
    raw["cost_rate"] = pd.to_numeric(raw["cost_rate"], errors="coerce").fillna(0.0)

    raw["line_cost"] = raw["hours"] * raw["cost_rate"]
    raw["is_external"] = raw["revenue"] > 0

    return raw

def build_summary_sheet_df(raw: pd.DataFrame, title: str) -> (pd.DataFrame, pd.DataFrame):
    # numeric + line cost
    raw = raw.copy()
    raw["hours"] = pd.to_numeric(raw["hours"], errors="coerce").fillna(0.0)
    raw["cost_rate"] = pd.to_numeric(raw["cost_rate"], errors="coerce").fillna(0.0)
    raw["line_cost"] = raw["hours"] * raw["cost_rate"]

    # external vs internal based on revenue > 0
    raw["is_external"] = raw["revenue"] > 0

    unique_client_rev = raw.loc[raw["is_external"], ["cp", "client_name", "revenue"]].drop_duplicates()
    cp_revenue = unique_client_rev.groupby("cp", as_index=False).agg(cp_revenue=("revenue", "sum"))
    client_count = unique_client_rev.groupby("cp", as_index=False).agg(client_count=("client_name", "nunique"))

    cp_costs = raw.loc[raw["is_external"]].groupby("cp", as_index=False).agg(costs_as_per_cp=("line_cost", "sum"))
    cp_internal = raw.loc[~raw["is_external"]].groupby("cp", as_index=False).agg(allocation_internal_time=("line_cost", "sum"))

    summary_df = (
        cp_revenue.merge(cp_costs, on="cp", how="outer")
                  .merge(cp_internal, on="cp", how="outer")
                  .merge(client_count, on="cp", how="outer")
    )

    for c in ["cp_revenue", "costs_as_per_cp", "allocation_internal_time", "client_count"]:
        summary_df[c] = summary_df[c].fillna(0)

    summary_df["margin"] = summary_df["cp_revenue"] - summary_df["costs_as_per_cp"] - summary_df["allocation_internal_time"]
    summary_df["margin_pct"] = summary_df.apply(lambda r: (r["margin"] / r["cp_revenue"]) if r["cp_revenue"] else 0, axis=1)

    summary_df = summary_df.rename(columns={
        "cp": "Details",
        "cp_revenue": "CP Revenue",
        "costs_as_per_cp": "Costs as per CP",
        "allocation_internal_time": "Allocation of internal time",
        "margin": "Margin (+ / -)",
        "margin_pct": "Margin %",
        "client_count": "Client Count",
    })

    summary_df = summary_df[[
        "Details", "CP Revenue", "Costs as per CP",
        "Allocation of internal time", "Margin (+ / -)", "Margin %", "Client Count"
    ]].sort_values("Details").reset_index(drop=True)

    # Sheet-ready formatting (title row + blank row + header row + data)
    headers = ["Details", "CP Revenue", "Costs as per CP", "Allocation of internal time", "Margin (+ / -)", "Margin %", "Client Count"]
    title_row = pd.DataFrame([[title] + [""] * (len(headers) - 1)], columns=headers)
    blank_row = pd.DataFrame([[""] * len(headers)], columns=headers)

    table = summary_df.copy()
    # Margin % formatting (avoid NaN/inf crashes)
    pct = pd.to_numeric(table["Margin %"], errors="coerce").fillna(0.0)
    table["Margin %"] = (pct * 100).round(0).astype("Int64").astype(str) + "%"

    for col in ["CP Revenue", "Costs as per CP", "Allocation of internal time", "Margin (+ / -)"]:
        table[col] = pd.to_numeric(table[col], errors="coerce").fillna(0.0).round(2)

    summary_sheet_df = pd.concat([title_row, blank_row, pd.DataFrame([headers], columns=headers), table], ignore_index=True)
    return summary_df, summary_sheet_df

def build_margin_by_customer(raw: pd.DataFrame) -> (pd.DataFrame, pd.DataFrame):
    raw = raw.copy()
    raw["hours"] = pd.to_numeric(raw["hours"], errors="coerce").fillna(0.0)
    raw["cost_rate"] = pd.to_numeric(raw["cost_rate"], errors="coerce").fillna(0.0)
    raw["line_cost"] = raw["hours"] * raw["cost_rate"]
    raw["revenue"] = pd.to_numeric(raw["revenue"], errors="coerce").fillna(0.0)

    # Table 1: client_name, cp, revenue, cost, margin
    unique_client_rev = raw[["cp", "client_name", "revenue"]].drop_duplicates()
    cost_by_client = raw.groupby(["cp", "client_name"], as_index=False).agg(cost=("line_cost", "sum"))
    margin_by_customer_df = unique_client_rev.merge(cost_by_client, on=["cp", "client_name"], how="left")
    margin_by_customer_df["cost"] = pd.to_numeric(margin_by_customer_df["cost"], errors="coerce").fillna(0.0)
    margin_by_customer_df["margin"] = margin_by_customer_df["revenue"] - margin_by_customer_df["cost"]
    margin_by_customer_df = margin_by_customer_df[["client_name", "cp", "revenue", "cost", "margin"]].sort_values(["cp", "client_name"]).reset_index(drop=True)

    # Table 2: pivot-style
    customer_rows = margin_by_customer_df.copy()
    customer_rows["Row Labels"] = "  " + customer_rows["client_name"].astype(str)
    customer_rows["Sum of Revenue"] = customer_rows["revenue"]
    customer_rows["Sum of Cost"] = customer_rows["cost"]
    customer_rows["Sum of Margin"] = customer_rows["margin"]
    customer_rows["Count of Customer"] = ""
    customer_rows = customer_rows[["cp", "Row Labels", "Sum of Revenue", "Sum of Cost", "Sum of Margin", "Count of Customer"]]

    cp_totals = (
        margin_by_customer_df.groupby("cp", as_index=False)
        .agg(Sum_of_Revenue=("revenue", "sum"), Sum_of_Cost=("cost", "sum"), Count_of_Customer=("client_name", "nunique"))
    )
    cp_totals["Row Labels"] = cp_totals["cp"].astype(str)
    cp_totals["Sum of Revenue"] = cp_totals["Sum_of_Revenue"]
    cp_totals["Sum of Cost"] = cp_totals["Sum_of_Cost"]
    cp_totals["Sum of Margin"] = ""  # blank for CP rows
    cp_totals["Count of Customer"] = cp_totals["Count_of_Customer"]
    cp_totals = cp_totals[["cp", "Row Labels", "Sum of Revenue", "Sum of Cost", "Sum of Margin", "Count of Customer"]]

    pivot_like_df = pd.concat([cp_totals, customer_rows], ignore_index=True)
    pivot_like_df["_is_cp_total"] = (pivot_like_df["Row Labels"] == pivot_like_df["cp"].astype(str))
    pivot_like_df = pivot_like_df.sort_values(
        by=["cp", "_is_cp_total", "Row Labels"],
        ascending=[True, False, True],
        key=lambda s: s.astype(str).str.lower(),
    ).drop(columns=["_is_cp_total"]).reset_index(drop=True)

    for col in ["Sum of Revenue", "Sum of Cost"]:
        pivot_like_df[col] = pd.to_numeric(pivot_like_df[col], errors="coerce").fillna(0.0).round(2)

    pivot_like_df["Sum of Margin"] = pivot_like_df["Sum of Margin"].apply(
        lambda v: round(float(v), 2) if str(v).strip() not in ["", "nan", "None"] else ""
    )

    return margin_by_customer_df, pivot_like_df

def build_title(company: str, month: str, year: str) -> str:
    company = (company or "").strip()
    month = (month or "").strip()
    year = (year or "").strip()
    middle = " ".join([x for x in [company, month, year] if x])
    if middle:
        return f"Summary of CP Wise Profitability Statement {middle}:"
    return "Summary of CP Wise Profitability Statement :"

def write_output_excel(out_path: Path, summary_sheet_df: pd.DataFrame, margin_by_customer_df: pd.DataFrame,
                      pivot_like_df: pd.DataFrame, raw: pd.DataFrame) -> None:
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        summary_sheet_df.to_excel(writer, sheet_name="summary", index=False)

        margin_by_customer_df.to_excel(writer, sheet_name="margin by customer", index=False, startrow=0, startcol=0)
        pivot_like_df.to_excel(writer, sheet_name="margin by customer", index=False, startrow=0, startcol=7)

        pd.DataFrame().to_excel(writer, sheet_name="detailed employee job costing", index=False)
        raw.to_excel(writer, sheet_name="raw data", index=False)


# -----------------------------
# GUI (Tkinter)
# -----------------------------
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Client Profitability v2")

        now = datetime.now()
        default_out = f"CP-{now.strftime('%Y%m%d-%H%M%S')}.xlsx"
        default_company = "ArightCo"
        default_month = now.strftime("%b")  # e.g. Oct
        default_year = now.strftime("%Y")

        self.var_outname = tk.StringVar(value=default_out)
        self.var_company = tk.StringVar(value=default_company)
        self.var_month = tk.StringVar(value=default_month)
        self.var_year = tk.StringVar(value=default_year)

        self.var_timesheet = tk.StringVar(value="")
        self.var_cost_rates = tk.StringVar(value="")
        self.var_client_info = tk.StringVar(value="")
        self.var_dest_dir = tk.StringVar(value="")

        self.build()

    def build(self):
        pad = {"padx": 8, "pady": 6}

        # Output name / Company / Month / Year
        row = 0
        tk.Label(self.root, text="Output file name (.xlsx):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_outname, width=45).grid(row=row, column=1, sticky="we", **pad)

        row += 1
        tk.Label(self.root, text="Company name:").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_company, width=45).grid(row=row, column=1, sticky="we", **pad)

        row += 1
        tk.Label(self.root, text="Month (e.g., Oct):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_month, width=45).grid(row=row, column=1, sticky="we", **pad)

        row += 1
        tk.Label(self.root, text="Year (YYYY):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_year, width=45).grid(row=row, column=1, sticky="we", **pad)

        # File pickers
        row += 1
        tk.Label(self.root, text="Timesheet report (required):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_timesheet, width=45).grid(row=row, column=1, sticky="we", **pad)
        tk.Button(self.root, text="Browse", command=self.pick_timesheet).grid(row=row, column=2, **pad)

        row += 1
        tk.Label(self.root, text="Cost rates (optional):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_cost_rates, width=45).grid(row=row, column=1, sticky="we", **pad)
        tk.Button(self.root, text="Browse", command=self.pick_cost_rates).grid(row=row, column=2, **pad)

        row += 1
        tk.Label(self.root, text="Client information (optional):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_client_info, width=45).grid(row=row, column=1, sticky="we", **pad)
        tk.Button(self.root, text="Browse", command=self.pick_client_info).grid(row=row, column=2, **pad)

        row += 1
        tk.Label(self.root, text="Destination folder (required):").grid(row=row, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.var_dest_dir, width=45).grid(row=row, column=1, sticky="we", **pad)
        tk.Button(self.root, text="Browse", command=self.pick_dest).grid(row=row, column=2, **pad)

        # Run
        row += 1
        tk.Button(self.root, text="Run", command=self.run, width=16).grid(row=row, column=1, sticky="e", **pad)

        self.root.grid_columnconfigure(1, weight=1)

    def pick_timesheet(self):
        p = filedialog.askopenfilename(title="Select timesheet_report.csv", filetypes=[("CSV files", "*.csv")])
        if p:
            self.var_timesheet.set(p)

    def pick_cost_rates(self):
        p = filedialog.askopenfilename(title="Select cost_rates.csv", filetypes=[("CSV files", "*.csv")])
        if p:
            self.var_cost_rates.set(p)

    def pick_client_info(self):
        p = filedialog.askopenfilename(title="Select client_information.csv", filetypes=[("CSV files", "*.csv")])
        if p:
            self.var_client_info.set(p)

    def pick_dest(self):
        p = filedialog.askdirectory(title="Select destination folder")
        if p:
            self.var_dest_dir.set(p)

    def run(self):
        try:
            timesheet_path_str = self.var_timesheet.get().strip()
            dest_dir_str = self.var_dest_dir.get().strip()

            if not timesheet_path_str:
                messagebox.showerror("Missing input", "Timesheet report is required.")
                return
            if not dest_dir_str:
                messagebox.showerror("Missing input", "Destination folder is required.")
                return

            timesheet_path = Path(timesheet_path_str)
            if not timesheet_path.exists():
                messagebox.showerror("File not found", f"Timesheet file not found:\n{timesheet_path}")
                return

            dest_dir = Path(dest_dir_str)
            out_name = self.var_outname.get().strip() or f"CP-{datetime.now().strftime('%Y%m%d-%H%M%S')}.xlsx"
            if not out_name.lower().endswith(".xlsx"):
                out_name += ".xlsx"
            out_path = dest_dir / out_name

            # local temp folder beside exe/script
            base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
            temp_dir = base_dir / "temp"
            temp_dir.mkdir(parents=True, exist_ok=True)

            # Load timesheet
            df = pd.read_csv(timesheet_path)
            df = normalize_cols(df)

            # Always generate templates (so user can reuse even when inputs exist)
            temp_rates = create_temp_cost_rates_template(df, temp_dir)
            temp_client_info = create_temp_client_information_template(df, temp_dir)

            # If optional input not provided -> STOP and instruct to fill templates
            cost_rates_path_str = self.var_cost_rates.get().strip()
            client_info_path_str = self.var_client_info.get().strip()

            if not cost_rates_path_str or not client_info_path_str:
                msg = "Missing one or more required mapping files.\n\n"
                if not cost_rates_path_str:
                    msg += f"- Cost rates not provided.\n  Template created at:\n  {temp_rates}\n\n"
                if not client_info_path_str:
                    msg += f"- Client information not provided.\n  Template created at:\n  {temp_client_info}\n\n"
                msg += "Fill these templates, then re-run and select them."
                messagebox.showinfo("Templates created", msg)
                return

            cost_rates_path = Path(cost_rates_path_str)
            client_info_path = Path(client_info_path_str)

            if not cost_rates_path.exists():
                messagebox.showerror("File not found", f"Cost rates file not found:\n{cost_rates_path}")
                return
            if not client_info_path.exists():
                messagebox.showerror("File not found", f"Client information file not found:\n{client_info_path}")
                return

            # Load mapping files
            rates = load_cost_rates(cost_rates_path)
            client_info = load_client_information(client_info_path)

            # Raw
            raw = build_raw(df, rates, client_info)

            # Title
            title = build_title(self.var_company.get(), self.var_month.get(), self.var_year.get())

            # Summary
            _, summary_sheet_df = build_summary_sheet_df(raw, title)

            # Margin by customer
            margin_by_customer_df, pivot_like_df = build_margin_by_customer(raw)

            # Write output
            write_output_excel(out_path, summary_sheet_df, margin_by_customer_df, pivot_like_df, raw)

            messagebox.showinfo("Done", f"Created:\n{out_path}")

        except Exception as e:
            messagebox.showerror("Error", str(e))


def main():
    root = tk.Tk()
    app = App(root)
    root.mainloop()


if __name__ == "__main__":
    main()