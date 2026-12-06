import re
import difflib

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from .tool_registry import tool

MAX_ROWS = 5000
TOP_N = 50
BINS = 50
VALID_CHARTS = {'bar', 'line', 'scatter', 'histogram', 'box'}
VALID_AGGS = {'sum', 'mean', 'median', 'count', 'min', 'max'}
COLOR = '#8b5cf6'

TRUE_WORDS = {'true', 't', 'yes', 'y', '1'}
BOOL_MAP = {**{w: True for w in TRUE_WORDS},
            **{w: False for w in ('false', 'f', 'no', 'n', '0')}}

OPERATOR_ALIASES = {
    '=': '==', 'eq': '==', 'equals': '==', 'is': '==',
    'ne': '!=', 'not_equals': '!=', '<>': '!=',
    'gt': '>', 'greater_than': '>', 'lt': '<', 'less_than': '<',
    'gte': '>=', 'lte': '<=',
    'not contains': 'not_contains', 'does_not_contain': 'not_contains',
    'isnull': 'is_null', 'is_na': 'is_null',
    'notnull': 'not_null', 'is_not_null': 'not_null',
}


# =====================================================================================
#                                   Helper functions
# =====================================================================================

def _norm(s) -> str:
    """'Net_Sales ' / 'net sales' / 'NET-SALES' all become 'net sales'."""
    return re.sub(r'[\s_\-]+', ' ', str(s)).strip().lower()


def resolve_column(df, name):
    if name is None or str(name).strip() == '':
        raise ValueError(f"No column name given. Available columns: {list(df.columns)}")

    for c in df.columns:                       # 1. exact match
        if str(c) == str(name):
            return c
    mapping = {}
    for c in df.columns:                       # 2. case/space/underscore-insensitive
        mapping.setdefault(_norm(c), c)
    key = _norm(name)
    if key in mapping:
        return mapping[key]

    close = difflib.get_close_matches(key, list(mapping), n=1, cutoff=0.6)
    hint = f" Did you mean '{mapping[close[0]]}'?" if close else ''
    raise ValueError(f"Column '{name}' not found.{hint} Available columns: {list(df.columns)}")


def _to_num(s: pd.Series) -> pd.Series:
    """Numbers stored as text ('1,200', '$5') become real numbers."""
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        return s
    cleaned = s.astype(str).str.replace(r'[,$€£₹\s]', '', regex=True)
    return pd.to_numeric(cleaned, errors='coerce')


def _mostly_numeric(s: pd.Series, nums: pd.Series, share: float = 0.9) -> bool:
    filled = s.notna().sum()
    return filled > 0 and nums.notna().sum() >= share * filled


def _to_datetime(s: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s):
        return s
    try:
        return pd.to_datetime(s, errors='coerce', format='mixed')
    except (TypeError, ValueError):
        return pd.to_datetime(s, errors='coerce')


def _normalize_expression(df: pd.DataFrame, new_column: str, expression: str) -> str:
    expr = str(expression).strip()

    # "new_col = Revenue - Cost"  ->  "Revenue - Cost"
    expr = re.sub(rf"^\s*[`'\"]?{re.escape(new_column)}[`'\"]?\s*=(?!=)\s*", "", expr)

    # df['Revenue'] / df["Revenue"]  ->  `Revenue`
    expr = re.sub(r"""df\[\s*['"](.+?)['"]\s*\]""", r"`\1`", expr)

    cols = sorted(map(str, df.columns), key=len, reverse=True)
    if not cols:
        return expr

    lookup = {}
    for c in cols:
        lookup.setdefault(c.lower(), c)

    # One pass: keep backticked/quoted text untouched, wrap bare column names
    pattern = re.compile(
        r"`[^`]*`|'[^']*'|\"[^\"]*\"|"
        r"(?<![\w`.])(" + "|".join(re.escape(c) for c in cols) + r")(?![\w`])",
        flags=re.IGNORECASE,
    )

    def repl(m):
        if m.group(1) is None:
            return m.group(0)
        return f"`{lookup[m.group(1).lower()]}`"

    return pattern.sub(repl, expr)



def _fuzzy_fix_names(df: pd.DataFrame, expr: str) -> str:
    """Replace leftover unknown words (typos like 'bouns') with the closest column name."""
    lookup = {}
    for c in df.columns:
        lookup.setdefault(_norm(c), c)
    keys = list(lookup)
    skip = {'and', 'or', 'not', 'in', 'True', 'False', 'None'}

    pattern = re.compile(r"`[^`]*`|'[^']*'|\"[^\"]*\"|\b([A-Za-z_]\w*)\b(?!\s*\()")

    def repl(m):
        word = m.group(1)
        if word is None or word in skip:
            return m.group(0)
        hit = difflib.get_close_matches(_norm(word), keys, n=1, cutoff=0.7)
        return f"`{lookup[hit[0]]}`" if hit else m.group(0)

    return pattern.sub(repl, expr)


# =====================================================================================
#                                Data transformation tools
# =====================================================================================

@tool('transform')
def drop_column(df: pd.DataFrame, column: str) -> pd.DataFrame:
    """Remove a column from the dataframe."""
    real_col = resolve_column(df, column)
    if df.shape[1] == 1:
        raise ValueError("Cannot drop the only column in the dataset.")
    return df.drop(columns=[real_col])


@tool('transform')
def rename_column(df: pd.DataFrame, new_name: str, old_name: str = None, column: str = None) -> pd.DataFrame:
    """
    Rename a dataframe column.

    Args:
        new_name: The new name for the column.
        old_name: The current name of the column.
        column: The current name of the column.
    """
    real_old = resolve_column(df, old_name or column)
    new_name = str(new_name).strip()
    if not new_name:
        raise ValueError("new_name cannot be empty.")
    if new_name != str(real_old) and new_name in map(str, df.columns):
        raise ValueError(f"A column named '{new_name}' already exists.")
    return df.rename(columns={real_old: new_name})


@tool('transform')
def change_column_type(df: pd.DataFrame, column: str, new_type: str) -> pd.DataFrame:
    """
    Change the data type of a column.

    Args:
        column: The exact name of the column to modify.
        new_type: The target data type. Options: 'numeric', 'int', 'float', 'datetime', 'string', 'boolean', 'category'.
    """
    real_col = resolve_column(df, column)
    t = str(new_type).strip().lower()
    out = df.copy()
    s = out[real_col]

    if t in ('numeric', 'int', 'integer', 'float'):
        new = _to_num(s)
        if s.notna().any() and new.notna().sum() == 0:
            raise ValueError(f"None of the values in '{real_col}' could be converted to numbers.")
        if t in ('int', 'integer'):
            new = new.round().astype('Int64')
        elif t == 'float':
            new = new.astype('float64')

    elif t in ('datetime', 'date', 'time'):
        new = _to_datetime(s)
        if s.notna().any() and new.notna().sum() == 0:
            raise ValueError(f"None of the values in '{real_col}' could be read as dates.")

    elif t in ('string', 'str', 'text'):
        new = s.astype('string')

    elif t in ('boolean', 'bool'):
        mapped = s.astype('string').str.strip().str.lower().map(BOOL_MAP)
        bad = mapped.isna() & s.notna()
        if bad.any():
            examples = s[bad].astype(str).unique()[:5].tolist()
            raise ValueError(f"Cannot convert '{real_col}' to boolean. Unrecognized values: {examples}")
        new = mapped.astype('boolean')

    elif t == 'category':
        new = s.astype('category')

    else:
        raise ValueError(f"Unsupported data type '{new_type}'. "
                         f"Use: numeric, int, float, datetime, string, boolean, category.")

    out[real_col] = new
    return out


@tool('transform')
def filter_rows(df: pd.DataFrame, column: str, operator: str, value: str = "") -> pd.DataFrame:
    """
    Filter rows based on a mathematical or text condition.
    Use this tool when the user says: "filter", "only show me", "keep rows", or "where".
    Do NOT use add_column for filtering.

    Args:
        column: The exact name of the column to filter on.
        operator: Must be one of: '==', '!=', '>', '<', '>=', '<=', 'contains', 'not_contains', 'is_null', 'not_null'.
        value: The value to compare against (leave empty for is_null/not_null).
    """
    real_col = resolve_column(df, column)
    op = str(operator).strip().lower()
    op = OPERATOR_ALIASES.get(op, op)
    s = df[real_col]

    if op == 'is_null':
        mask = s.isna()
    elif op == 'not_null':
        mask = s.notna()
    elif op in ('contains', 'not_contains'):
        hit = s.astype('string').str.contains(str(value), na=False, case=False, regex=False)
        mask = hit if op == 'contains' else ~hit
    elif op in ('==', '!=', '>', '<', '>=', '<='):
        mask = _compare(s, op, value, real_col)
    else:
        raise ValueError(f"Unsupported operator '{operator}'. Use one of: "
                         f"==, !=, >, <, >=, <=, contains, not_contains, is_null, not_null")

    mask = pd.Series(mask, index=df.index).fillna(False).astype(bool)
    return df[mask].reset_index(drop=True)


def _compare(s: pd.Series, op: str, value, col: str):
    ops = {
        '==': lambda a, b: a == b, '!=': lambda a, b: a != b,
        '>': lambda a, b: a > b, '<': lambda a, b: a < b,
        '>=': lambda a, b: a >= b, '<=': lambda a, b: a <= b,
    }
    text = str(value).strip()

    if pd.api.types.is_bool_dtype(s):
        left, val = s, text.lower() in TRUE_WORDS

    elif pd.api.types.is_numeric_dtype(s):
        try:
            left, val = s, float(text.replace(',', ''))
        except ValueError:
            raise ValueError(f"'{value}' is not a number, but '{col}' is numeric.")

    elif pd.api.types.is_datetime64_any_dtype(s):
        val = pd.to_datetime(text, errors='coerce')
        if pd.isna(val):
            raise ValueError(f"'{value}' is not a valid date for column '{col}'.")
        left = s

    else:  # text column
        nums = _to_num(s)
        try:
            num_val = float(text.replace(',', ''))
        except ValueError:
            num_val = None
        if num_val is not None and _mostly_numeric(s, nums):
            left, val = nums, num_val              # numbers stored as text
        elif op in ('==', '!='):
            left, val = s.astype('string').str.strip().str.lower(), text.lower()
        else:
            raise ValueError(f"Operator '{op}' needs a numeric or date column, but '{col}' is text.")

    return ops[op](left, val)


@tool('transform')
def duplicate_column(df: pd.DataFrame, column: str, new_column_name: str) -> pd.DataFrame:
    """
    Duplicate or copy an existing column into a new column.
    Use this when the user says "duplicate", "copy", or "clone" a column.

    Args:
        column: The exact name of the existing column to duplicate.
        new_column_name: The name for the newly copied column.
    """
    real_col = resolve_column(df, column)
    new_name = str(new_column_name).strip()
    if not new_name:
        raise ValueError("new_column_name cannot be empty.")
    if new_name in map(str, df.columns):
        raise ValueError(f"A column named '{new_name}' already exists.")
    out = df.copy()
    out[new_name] = out[real_col].copy()
    return out


@tool('transform')
def move_column(df: pd.DataFrame, column: str, target_column: str, position: str) -> pd.DataFrame:
    """
    Move a column to a specific position (before or after another column).
    Use this when the user says "move", "reorder", "place before", or "put after".

    Args:
        column: The exact name of the column to move.
        target_column: The exact name of the reference column to position it relative to.
        position: Must be exactly "before" or "after".
    """
    col_to_move = resolve_column(df, column)
    ref_col = resolve_column(df, target_column)
    position = str(position).strip().lower()

    if position not in ('before', 'after'):
        raise ValueError("Position must be 'before' or 'after'.")
    if col_to_move == ref_col:
        raise ValueError("Column and target_column must be different.")

    cols = list(df.columns)
    cols.remove(col_to_move)
    ref_idx = cols.index(ref_col)
    cols.insert(ref_idx if position == 'before' else ref_idx + 1, col_to_move)
    return df[cols]


@tool('transform')
def add_column(df: pd.DataFrame, new_column: str, expression: str) -> pd.DataFrame:
    """
    Create a new column using a pandas expression.
    Use column names directly, e.g. 'Revenue - Cost' or 'Price * 1.2'.
    """
    new_column = str(new_column).strip()
    if not new_column:
        raise ValueError("new_column cannot be empty.")

    df_copy = df.copy()
    cleaned = _normalize_expression(df_copy, new_column, expression)

    # Columns used in the expression that hold numbers as text are converted
    # for the calculation only, so the stored data stays untouched.
    fixes = {}
    for name in set(re.findall(r"`([^`]*)`", cleaned)):
        if name in df_copy.columns:
            s = df_copy[name]
            if not pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_datetime64_any_dtype(s):
                nums = _to_num(s)
                if _mostly_numeric(s, nums):
                    fixes[name] = nums
    eval_df = df_copy.assign(**fixes) if fixes else df_copy

    try:
        result = eval_df.eval(cleaned, engine="python")
        if isinstance(result, pd.Series):
            result = result.replace([np.inf, -np.inf], np.nan)  # divide-by-zero
        df_copy[new_column] = result
        return df_copy
    except Exception as e:
        raise ValueError(
            f"Failed to evaluate '{cleaned}' (original: '{expression}'). "
            f"Available columns: {list(df_copy.columns)}. Error: {e}"
        )


@tool('transform')
def map_column(df: pd.DataFrame, new_column: str, source_column: str, mapping: dict) -> pd.DataFrame:
    """
    Create a new column by mapping existing values to new ones,
    e.g. {'male': 1, 'female': 0}. Unmapped values are kept as-is.
    """
    real_col = resolve_column(df, source_column)
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("mapping must be a non-empty dictionary, e.g. {'male': 1, 'female': 0}.")

    df_copy = df.copy()
    norm = {str(k).strip().lower(): v for k, v in mapping.items()}
    src = df_copy[real_col]
    keys = src.astype(str).str.strip().str.lower()

    mapped = keys.map(norm)
    df_copy[str(new_column).strip()] = mapped.where(keys.isin(norm.keys()), src)
    return df_copy


# =====================================================================================
#                                    Analytics tools
# =====================================================================================

@tool('analysis')
def count_nulls(df: pd.DataFrame) -> dict:
    """
    Count the number of missing, null, NaN, or empty values across the dataset.
    Use this specifically when the user asks about "missing data", "empty cells", or "null values".
    """
    nulls = df.isnull().sum()
    items = [{'label': str(col), 'value': int(c)} for col, c in nulls.items() if c > 0]

    if items:
        top = max(items, key=lambda x: x['value'])
        insight = f"{top['label']} has the highest number of missing values ({top['value']:,})."
    else:
        insight = "No missing values found in the dataset."

    return {'type': 'metric_list', 'title': 'Missing Values', 'items': items, 'insight': insight}


@tool('analysis')
def count_values(df: pd.DataFrame, column: str, target_value: str = "") -> dict:
    """
    Count the occurrences of specific values or categories in a single column.
    Use this for "group by", "how many of each", or counting a specific item (e.g., "how many males").
    CRITICAL: Do NOT use this tool for finding missing or null values (use count_nulls instead).

    Args:
        column: The exact name of the column.
        target_value: (Optional) The specific value to count. Leave empty to count all unique values.
    """
    real_col = resolve_column(df, column)
<<<<<<< HEAD
    
    if target_value:
        # User asked for a specific value (case-insensitive string match)
        count = (df[real_col].astype(str).str.lower() == str(target_value).lower()).sum()
        # Return a tiny 1-row dataframe with just that specific count
        return pd.DataFrame({real_col: [target_value], 'Count': [count]})
    else:
        # User asked for all counts
        counts_df = df[real_col].value_counts().reset_index()
        counts_df.columns = [real_col, 'Count']
        return counts_df
    
    
#===================================================================================================
#                                      Calculate Statistic Tool
#===================================================================================================
    
=======
    s = df[real_col]

    if target_value not in ("", None):
        target = str(target_value).strip().lower()
        count = int((s.astype('string').str.strip().str.lower() == target).sum())
        return {
            'type': 'metric_list',
            'title': f"Count in {real_col}",
            'items': [{'label': str(target_value), 'value': count}],
            'insight': f"'{target_value}' appears {count:,} times in {real_col}.",
        }

    vc = s.value_counts()
    items = [{'label': str(k), 'value': int(v)} for k, v in vc.head(TOP_N).items()]
    insight = f"{items[0]['label']} is the most common value ({items[0]['value']:,})." if items else None
    if len(vc) > TOP_N:
        insight = f"Top {TOP_N} of {len(vc):,} unique values. " + (insight or '')
    return {'type': 'metric_list', 'title': f"Counts of {real_col}", 'items': items, 'insight': insight}


>>>>>>> main
@tool('analysis')
def calculate_statistic(df, column_name: str, stat_type: str):
    """
    Calculates a specific statistical value for a numeric column.
    stat_type must be one of: 'mean', 'median', 'mode', 'min', 'max', 'sum', 'std', 'count'
    """
    if isinstance(column_name, list):
        raise ValueError("Please request one column at a time.")

    col = resolve_column(df, column_name)
    stat = str(stat_type).strip().lower()
    stat = {'average': 'mean', 'avg': 'mean', 'stdev': 'std', 'total': 'sum'}.get(stat, stat)

    s = _to_num(df[col])
    if not _mostly_numeric(df[col], s, share=0.5):
        raise ValueError(f"Cannot calculate {stat} on non-numeric column '{col}'.")
    s = s.dropna()

    funcs = {
        'mean': s.mean, 'median': s.median, 'min': s.min, 'max': s.max,
        'sum': s.sum, 'std': s.std, 'count': s.count,
        'mode': lambda: s.mode().iloc[0],
    }
    if stat not in funcs:
        raise ValueError(f"'{stat_type}' is not supported. Use one of: {sorted(funcs)}")

    result = funcs[stat]()
    if pd.isna(result):
        raise ValueError(f"Could not calculate {stat} for '{col}' (no valid values).")

    return {"type": "stat", "column": col, "statistic": stat, "value": round(float(result), 2)}


# =====================================================================================
#                                      Charting tool
# =====================================================================================

def _to_sortable(s: pd.Series) -> pd.Series:
    """Line charts need x in true order: dates as dates, numbers as numbers."""
    if pd.api.types.is_numeric_dtype(s) or pd.api.types.is_datetime64_any_dtype(s):
        return s
    dates = _to_datetime(s)
    if dates.notna().mean() >= 0.8:
        return dates
    nums = _to_num(s)
    if nums.notna().mean() >= 0.8:
        return nums
    return s


def _box_stats(g: pd.Series) -> dict:
    q1, med, q3 = g.quantile([.25, .5, .75])
    iqr = q3 - q1
    return {
        'q1': q1, 'median': med, 'q3': q3,
        'low': g[g >= q1 - 1.5 * iqr].min(),
        'high': g[g <= q3 + 1.5 * iqr].max(),
    }


def _style(fig):
    fig.update_layout(
        paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
        font_color='#cbd5e1',
        xaxis=dict(gridcolor='#334155', zerolinecolor='#334155', tickangle=-45, automargin=True),
        yaxis=dict(gridcolor='#334155', zerolinecolor='#334155', automargin=True),
        height=420, margin=dict(l=10, r=10, t=40, b=10),
    )
    return fig


@tool(tool_type='analysis')
def create_chart(df, chart_type, x, y=None, agg='sum'):
    """
    Draw a chart. chart_type: bar, line, scatter, histogram, box.
    x: column for the x-axis. y: numeric column (required for line, scatter, box).
    agg: how to combine rows for bar/line: sum, mean, median, count, min, max.
    Use mean for 'average', count for 'how many'.
    """
    chart_type = str(chart_type).strip().lower()
    agg = str(agg).strip().lower()
    if chart_type not in VALID_CHARTS:
        raise ValueError(f"Unsupported chart type '{chart_type}'. Use one of: {sorted(VALID_CHARTS)}")
    if agg not in VALID_AGGS:
        agg = 'sum'

    x_col = resolve_column(df, x)
    y_col = resolve_column(df, y) if y and chart_type != 'histogram' else None
    if chart_type in {'line', 'scatter', 'box'} and not y_col:
        raise ValueError(f"'{chart_type}' chart needs a y column. Available: {list(df.columns)}")

    # Only the needed columns are copied; the stored dataset is never touched
    plot_df = df[[c for c in dict.fromkeys((x_col, y_col)) if c]].copy()

    if y_col and y_col != x_col:
        plot_df[y_col] = _to_num(plot_df[y_col])
        plot_df = plot_df.dropna(subset=[y_col])
        if plot_df.empty:
            raise ValueError(f"Column '{y_col}' has no numeric values to plot.")

    note = ''

    # BAR: group ALL rows, then keep the top N
    if chart_type == 'bar':
        if y_col:
            data = plot_df.groupby(x_col, dropna=True)[y_col].agg(agg).reset_index()
            label = f"{agg.title()} of {y_col} by {x_col}"
        else:
            data = plot_df[x_col].value_counts().reset_index()
            data.columns = [x_col, 'count']
            y_col = 'count'
            label = f"Count by {x_col}"
        total = len(data)
        data = data.sort_values(y_col, ascending=False).head(TOP_N)
        if total > TOP_N:
            note = f" (top {TOP_N} of {total})"
        fig = px.bar(data, x=x_col, y=y_col)
        fig.update_traces(marker_color=COLOR)

    # LINE: group ALL rows, sort by true x order, thin out for display
    elif chart_type == 'line':
        plot_df[x_col] = _to_sortable(plot_df[x_col])
        plot_df = plot_df.dropna(subset=[x_col])
        data = plot_df.groupby(x_col)[y_col].agg(agg).reset_index().sort_values(x_col)
        if len(data) > MAX_ROWS:
            data = data.iloc[::len(data) // MAX_ROWS + 1]
            note = " (downsampled for display)"
        label = f"{agg.title()} of {y_col} over {x_col}"
        fig = px.line(data, x=x_col, y=y_col)
        fig.update_traces(line_color=COLOR)

    # HISTOGRAM: bin ALL rows
    elif chart_type == 'histogram':
        nums = _to_num(plot_df[x_col])
        if nums.notna().mean() >= 0.5:
            vals = nums.dropna().to_numpy()
            counts, edges = np.histogram(vals, bins=BINS)
            centers = (edges[:-1] + edges[1:]) / 2
            fig = go.Figure(go.Bar(x=centers, y=counts, width=np.diff(edges) * 0.95,
                                   marker_color=COLOR))
            fig.update_layout(xaxis_title=x_col, yaxis_title='count')
            label = f"Distribution of {x_col} ({len(vals):,} rows)"
        else:
            vc = plot_df[x_col].value_counts()
            if len(vc) > TOP_N:
                note = f" (top {TOP_N} of {len(vc)})"
            vc = vc.head(TOP_N)
            fig = go.Figure(go.Bar(x=vc.index.astype(str), y=vc.values, marker_color=COLOR))
            label = f"Distribution of {x_col}"

    # BOX: quartiles and whiskers computed from ALL rows per group
    elif chart_type == 'box':
        groups = plot_df[x_col].value_counts().head(TOP_N).index
        if plot_df[x_col].nunique() > TOP_N:
            note = f" (top {TOP_N} groups by size)"
        sub = plot_df[plot_df[x_col].isin(groups)]
        rows = [{'group': str(k), **_box_stats(g)} for k, g in sub.groupby(x_col)[y_col]]
        stats = pd.DataFrame(rows)
        fig = go.Figure(go.Box(
            x=stats['group'],
            q1=stats['q1'], median=stats['median'], q3=stats['q3'],
            lowerfence=stats['low'], upperfence=stats['high'],
            marker_color=COLOR,
        ))
        label = f"{y_col} by {x_col}"

    # SCATTER: every dot if small, density map of ALL rows if large
    else:
        plot_df[x_col] = _to_num(plot_df[x_col])
        plot_df = plot_df.dropna(subset=[x_col])
        if plot_df.empty:
            raise ValueError(f"Column '{x_col}' has no numeric values for a scatter plot.")
        label = f"{y_col} vs {x_col}"
        if len(plot_df) <= MAX_ROWS:
            fig = px.scatter(plot_df, x=x_col, y=y_col)
            fig.update_traces(marker_color=COLOR)
        else:
            counts, xe, ye = np.histogram2d(plot_df[x_col], plot_df[y_col], bins=60)
            fig = go.Figure(go.Heatmap(
                z=counts.T, x=(xe[:-1] + xe[1:]) / 2, y=(ye[:-1] + ye[1:]) / 2,
                colorscale='Purples', colorbar=dict(title='rows'),
            ))
            fig.update_layout(xaxis_title=x_col, yaxis_title=y_col)
            note = f" (density of all {len(plot_df):,} rows)"

    _style(fig)
    return {
        'type': 'chart',
        'title': f"{label}{note}",
        'chart_html': fig.to_html(
            full_html=False, include_plotlyjs=False,
            config={'responsive': True, 'displayModeBar': False},
        ),
    }