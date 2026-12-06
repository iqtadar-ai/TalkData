import os
import uuid
import html
import json
import time

import pandas as pd
from django.conf import settings
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.shortcuts import render, redirect
from supabase import create_client, Client

<<<<<<< HEAD
from .utils import auto_log_to_supabase

# ---------- Load uploaded file into a DataFrame ----------
=======
from .ai_agent import get_tool_calls, explain_results, AIServiceUnavailable
from . import tools  # noqa: F401  (importing registers the tools)
from .tool_registry import TOOLS, TOOL_TYPES
from .utils import generate_diff_stats

MAX_RETRIES = 2          # how many times Gemini may fix its own mistake
MAX_CHAT_MESSAGES = 60   # keeps the session small
MAX_HISTORY = 6          # 1 original + 5 edits
PREVIEW_ROWS = {'preview': 50, 'all_rows': 500, 'full': 2000}
TYPE_NAMES = {
    'int64': 'int', 'int32': 'int', 'float64': 'float', 'float32': 'float',
    'object': 'str', 'string': 'str', 'bool': 'bool', 'category': 'cat',
}


class NoToolCalls(Exception):
    """The AI returned an empty plan."""


# ---------- File helpers ----------
>>>>>>> main

def load_uploaded_dataframe(path):
    if path.endswith('.csv'):
        return pd.read_csv(path)
    elif path.endswith(('.xlsx', '.xls')):
        return pd.read_excel(path)
    elif path.endswith('.json'):
        return pd.read_json(path)
    elif path.endswith('.parquet'):
        return pd.read_parquet(path)
    raise ValueError('Unsupported file format')


def save_internal_dataframe(df):
    working_dir = settings.MEDIA_ROOT / 'working'
    working_dir.mkdir(parents=True, exist_ok=True)

    path = working_dir / f'{uuid.uuid4()}.parquet'

    df = df.copy()                       # never mutate the caller's dataframe
    df.columns = df.columns.astype(str)  # parquet needs string column names
    for col in df.select_dtypes(include=['object']).columns:
        df[col] = df[col].astype('string')
    df.to_parquet(path)
    return str(path)


def load_internal_dataframe(path):
    return pd.read_parquet(path)


def delete_files(paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


# ---------- AI command pipeline ----------

def parse_tool_calls(response):
    cleaned = response.replace('```json', '').replace('```', '').strip()
    calls = json.loads(cleaned)
    if isinstance(calls, dict):
        calls = [calls]
    if not calls:
        raise NoToolCalls()
    if not isinstance(calls, list):
        raise ValueError('AI returned an unexpected structure. Expected a list of tool calls.')
    return calls


def execute_calls(df, calls):
    """Run every tool on the FULL dataframe. Returns (df, analysis_cards, changed)."""
    cards = []
    changed = False

    for call in calls:
        if not isinstance(call, dict):
            raise ValueError('AI hallucinated the JSON structure. Expected a dictionary.')

        tool_name = call.get('tool')
        args = call.get('args') or {}

        if not isinstance(tool_name, str):
            raise ValueError(f"'tool' must be a text string, got {type(tool_name).__name__}.")
        if tool_name not in TOOLS:
            raise ValueError(f"Unknown tool '{tool_name}'. Available tools: {sorted(TOOLS)}")
        if not isinstance(args, dict):
            raise ValueError(f"'args' for '{tool_name}' must be an object.")

        try:
            result = TOOLS[tool_name](df, **args)
        except Exception as e:
            raise ValueError(f"Tool '{tool_name}' failed with args {args}: {e}")

        if TOOL_TYPES.get(tool_name) == 'transform':
            df = result
            changed = True
        else:
            cards.append(result)

    return df, cards, changed


def run_command(command, df):
    """
    Ask the AI for a plan, run it, and if a step fails, show the AI the error
    and let it try again. Each attempt starts from the ORIGINAL df, so a failed
    plan never leaves a half-modified dataset behind.
    """
    columns = df.columns.tolist()
    prompt = command
    last_error = None

    for _ in range(MAX_RETRIES + 1):
        response = get_tool_calls(prompt, columns)
        if not response:
            raise ValueError('The AI assistant did not return a valid response.')

        try:
            calls = parse_tool_calls(response)
            return execute_calls(df, calls)
        except (NoToolCalls, AIServiceUnavailable):
            raise
        except (json.JSONDecodeError, ValueError) as e:
            last_error = e
            prompt = (
                f"{command}\n\n"
                f"Your previous answer failed with this error: {e}\n"
                f"Fix the problem and return corrected tool calls."
            )

    raise ValueError(f'Failed after {MAX_RETRIES + 1} attempts. Last error: {last_error}')


# ---------- Preview ----------

def simple_type(dtype):
    s = str(dtype)
    return 'date' if s.startswith('datetime') else TYPE_NAMES.get(s, s)


def build_preview_html(df, view):
    preview_df = df.head(PREVIEW_ROWS[view])

    # Escape every cell (NaN becomes blank). Only our own badges stay as real HTML.
    safe = preview_df.astype(object).where(preview_df.notna(), '')
    safe = safe.apply(lambda col: col.map(lambda v: html.escape(str(v))))

    safe.columns = [
        f'{html.escape(str(c))} <span class="badge bg-secondary text-light ms-1" '
        f'style="font-size:0.6rem;padding:0.2em 0.4em;opacity:0.8;">'
        f'{simple_type(df[c].dtype)}</span>'
        for c in df.columns
    ]

    return safe.to_html(
        classes='table table-striped table-dark-custom',
        index=True, justify='left',
        escape=False,  # safe: everything was escaped above
    ), len(preview_df)


# ---------- Main view ----------

def home(request):
    context = {}
    df = None  # loaded at most once per request

    internal_path = request.session.get('dataset_path')

    if internal_path and not os.path.exists(internal_path):
        request.session.pop('dataset_path', None)
        internal_path = None
        context['error'] = 'Your previous dataset expired or was removed from the server. Please re-upload.'

    if 'chat_history' not in request.session:
        request.session['chat_history'] = []
    chat_history = request.session['chat_history']

    # ---------- Handle command form ----------
    if request.method == 'POST' and request.POST.get('command'):
        command = request.POST.get('command')
        chat_history.append({
            "role": "user", "text": command, "time": time.strftime("%I:%M %p")
        })

        if internal_path:
            df = load_internal_dataframe(internal_path)
            old_shape = df.shape
            old_cols = set(df.columns)

            ai_text = "I've processed your request."
            stats = []
<<<<<<< HEAD
            
            is_success = False
            tools_string_clean = "None"
            notes_string = "Execution bypassed or failed early."
=======
            dataset_changed = False
            new_df = df
>>>>>>> main

            try:
                start_time = time.perf_counter()
                new_df, analysis_cards, dataset_changed = run_command(command, df)
                exec_time = round(time.perf_counter() - start_time, 2)

                if dataset_changed:
                    stats.extend(generate_diff_stats(
                        old_shape, old_cols, new_df.shape, set(new_df.columns)
                    ))
                    ai_text = "I've updated the dataset based on your instructions."

                if analysis_cards:
                    charts = [c for c in analysis_cards if c.get('type') == 'chart']
                    context['charts'] = charts
                    if charts:
                        ai_text = "I've generated the visualization for you. It's ready in the Visualization tab."
                    else:
                        try:
                            ai_text = explain_results(command, analysis_cards)
                        except Exception as e:
                            ai_text = (f"Calculated successfully, but the summary failed: {e}\n"
                                       f"Raw data: {analysis_cards}")

                stats.append({"label": "Execution time", "value": f"{exec_time} seconds"})

            except AIServiceUnavailable as e:
                ai_text = f"AI Service Unavailable: {e}"
            except NoToolCalls:
                ai_text = "I couldn't find that exact column in the dataset. Please check the spelling and try again."
            except Exception as e:
<<<<<<< HEAD
                ai_text = f"AI error: {str(e)}"
                ai_call_failed = True

            if not ai_call_failed:
                cleaned = response.replace('```json', '').replace('```', '').strip()

                try:
                    tool_calls = json.loads(cleaned)
                    
                    # Guardrail: Catch if the AI refused to guess and returned an empty array
                    if not tool_calls:
                        ai_text = "I couldn't find that exact column in the dataset. Please check the spelling and try again."
                        ai_call_failed = True
                    
                    if not ai_call_failed:
                        if isinstance(tool_calls, dict):
                            tool_calls = [tool_calls]

                        analysis_cards = []
                        context.setdefault('charts', [])
                        
                        tools_used_clean = []
                        tools_used_details = []
                        
                        for call in tool_calls:
                            if not isinstance(call, dict):
                                raise ValueError("AI hallucinated the JSON structure. Expected a dictionary.")

                            tool_name = call.get('tool')
                            args = call.get('args') or {}

                            if tool_name:
                                tools_used_clean.append(tool_name)
                                
                                                        
                                if args:
                                    arg_str = ", ".join([f"{k}={v}" for k, v in args.items()])
                                    tools_used_details.append(f"{tool_name}({arg_str})")
                                else:
                                    # If no args, just log it as function()
                                    tools_used_details.append(f"{tool_name}()")
                                    
                                    
                            if not isinstance(tool_name, str):
                                raise ValueError("AI schema error: 'tool' must be a text string.")

                            if tool_name not in TOOLS:
                                raise ValueError(f"AI hallucinated an unknown tool: '{tool_name}'")

                            if tool_name in TOOLS:
                                tool = TOOLS[tool_name]
                                result = tool(df, **args)

                                if TOOL_TYPES.get(tool_name) == 'transform':
                                    df = result
                                    dataset_changed = True
                                else:
                                    analysis_cards.append(result)
                        
                        # ... (your for loop ends here) ...
                        
                        is_success = True
                        tools_string_clean = ", ".join(tools_used_clean)
                        notes_string = "Args used: " + "; ".join(tools_used_details)
                        
                        # ⏱️ 1. CALCULATE TIME HERE SO STATS CAN USE IT
                        end_time = time.perf_counter()
                        exec_time = round(end_time - start_time, 2)

                        # Build stats if dataset changed
                        if dataset_changed:
                            new_shape = df.shape
                            new_cols = set(df.columns)
                            stats.extend(generate_diff_stats(old_shape, old_cols, new_shape, new_cols))
                            ai_text = "I've updated the dataset based on your instructions."

                        # Generate LLM explanation if there are analysis cards
                        if analysis_cards:
                            try:
                                charts = [c for c in analysis_cards if c.get('type') == 'chart']
                                context['charts'] = charts
                                if charts:
                                    ai_text = "I've generated the visualization for you. It's ready in the Visualization tab."
                                else:
                                    ai_text = explain_results(command, analysis_cards)
                            except Exception as e:
                                ai_text = f"Successfully calculated, but failed to generate summary: {str(e)}"
                            except Exception:
                                pass

                        # This is now SAFE because exec_time was calculated above
                        stats.append({"label": "Execution time", "value": f"{exec_time} seconds"})

                except json.JSONDecodeError:
                    ai_text = "Could not parse the AI response. Please try phrasing it differently."
                    is_success = False
                    tools_string_clean = "JSON Decode Error"
                    notes_string = "Failed to parse JSON output."
                    
                except Exception as e:
                    failed_tool = locals().get('tool_name', 'Unknown')
                    failed_args = locals().get('args') or {}
                    
                    tools_string_clean = failed_tool
                    
                    # Safely format the failed tool string
                    if failed_args:
                        arg_str = ", ".join([f"{k}={v}" for k, v in failed_args.items()])
                        notes_string = f"{failed_tool}({arg_str})" 
                    else:
                        notes_string = f"{failed_tool}()"
                    
                    ai_text = f"Error running '{failed_tool}' with args {failed_args}: {str(e)}"
                    is_success = False    
                 
                # ⏱️ 4. RE-CALCULATE TIME FOR THE LOGGER
                # If an error skipped the try block, exec_time wouldn't exist out here.
                # Calculating it again guarantees the logger always has the total time.
                
                final_end_time = time.perf_counter()
                final_exec_time = round(final_end_time - start_time, 2)
                # 🎯 AUTO-LOGGER 
                try:
                    current_dataset = request.session.get('dataset_name', 'Unknown Dataset')
                    
                    
                    final_tools = locals().get('tools_string_clean', 'No Tool (API Failed/Empty)')
                    final_notes = locals().get('notes_string', 'Execution failed before tool parsing.')
                    final_status = locals().get('is_success', False)
                    
                    
                    auto_log_to_supabase(
                        prompt=command, 
                        df=df, 
                        tool_name=final_tools, # Will now look like "statistic(stat_type=mean)"
                        is_success=final_status, 
                        execution_time=final_exec_time,
                        dataset_name=current_dataset, # Passing the real name!
                        notes=final_notes  # Now includes the args used for the tool
                    )
                except Exception as log_error:
                    print(f"Supabase Logger failed silently: {log_error}")
                    
                    
=======
                # Nothing was saved, so the dataset is exactly as it was.
                ai_text = f"I couldn't complete that request. {e}"
                dataset_changed = False

>>>>>>> main
            if dataset_changed:
                df = new_df
                new_path = save_internal_dataframe(df)

                history = request.session.get('history', [internal_path])
                idx = request.session.get('history_index', 0)

                # Drop abandoned "redo" states and delete their files
                delete_files(history[idx + 1:])
                history = history[:idx + 1]
                history.append(new_path)

                # Rolling window
                while len(history) > MAX_HISTORY:
                    delete_files([history.pop(0)])

                request.session['history'] = history
                request.session['history_index'] = len(history) - 1
                request.session['dataset_path'] = new_path
                internal_path = new_path

            chat_history.append({
                "role": "ai", "text": ai_text, "stats": stats,
                "time": time.strftime("%I:%M %p"),
            })
            request.session['chat_history'] = chat_history[-MAX_CHAT_MESSAGES:]
            request.session.modified = True

        context['chat_history'] = request.session['chat_history']

    # ---------- Handle upload dataset ----------
    elif request.method == 'POST' and request.FILES.get('dataset'):
        file = request.FILES['dataset']
        fs = FileSystemStorage(location=settings.MEDIA_ROOT / 'uploads')
        filename = fs.save(file.name, file)
        uploaded_path = fs.path(filename)

        try:
            new_df = load_uploaded_dataframe(uploaded_path)
            new_path = save_internal_dataframe(new_df)

            # Remove the previous dataset's files
            delete_files(request.session.get('history', []))

            request.session['dataset_path'] = new_path
            request.session['history'] = [new_path]
            request.session['history_index'] = 0
<<<<<<< HEAD
            request.session['dataset_name'] = file.name
            
=======
            internal_path = new_path
            df = new_df
>>>>>>> main
            context['message'] = 'Dataset uploaded successfully.'
        except Exception as e:
            context['error'] = str(e)
            internal_path = None
        finally:
            delete_files([uploaded_path])  # raw upload is no longer needed

        request.session['chat_history'] = []
        context['chat_history'] = []
        request.session.modified = True

    # ---------- Build preview on EVERY request ----------
    if 'chat_history' not in context:
        context['chat_history'] = chat_history

    if internal_path:
        if df is None:
            df = load_internal_dataframe(internal_path)

        context['shape'] = df.shape
        context['columns'] = df.columns.tolist()

        view = request.GET.get('view', 'preview')
        if view not in PREVIEW_ROWS:
            view = 'preview'
        context['preview_mode'] = view

        context['preview'], context['shown_rows'] = build_preview_html(df, view)

        history = request.session.get('history', [])
        idx = request.session.get('history_index', 0)
        context['can_undo'] = idx > 0
        context['can_redo'] = idx < len(history) - 1

    return render(request, 'assistant/home.html', context)


# -------------------------- Undo/Redo Actions --------------------------

def undo_action(request):
    history = request.session.get('history', [])
    idx = request.session.get('history_index', 0)

    if idx > 0:
        request.session['history_index'] = idx - 1
        request.session['dataset_path'] = history[idx - 1]
        request.session.modified = True
    return redirect('home')


def redo_action(request):
    history = request.session.get('history', [])
    idx = request.session.get('history_index', 0)

    if idx < len(history) - 1:
        request.session['history_index'] = idx + 1
        request.session['dataset_path'] = history[idx + 1]
        request.session.modified = True
    return redirect('home')

<<<<<<< HEAD
=======

# ------------------------------ matrix testing ------------------------------

def test_matrix(request):
    if request.method == 'POST':
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")

        if not url or not key:
            messages.error(request, "Supabase credentials missing in .env file.")
            return redirect('test_matrix')

        try:
            supabase: Client = create_client(url, key)
            selected_tools = request.POST.getlist('tool_routed')
            tools_string = ", ".join(selected_tools) if selected_tools else "None"

            data = {
                "tester_name": request.POST.get('tester_name'),
                "dataset_name": request.POST.get('dataset_name'),
                "dataset_link": request.POST.get('dataset_link', ''),
                "dataset_rows": int(request.POST.get('dataset_rows') or 0),
                "dataset_columns": int(request.POST.get('dataset_columns') or 0),
                "prompt": request.POST.get('prompt'),
                "tool_routed": tools_string,
                "is_success": request.POST.get('is_success') == 'True',
                "execution_time": float(request.POST.get('execution_time') or 0.0),
                "human_rating": int(request.POST.get('rating')),
                "tester_notes": request.POST.get('notes', ''),
            }

            supabase.table("test_metrics").insert(data).execute()
            messages.success(request, "Test logged successfully! Ready for the next one.")

        except Exception as e:
            messages.error(request, f"Failed to log test: {str(e)}")

        return redirect('test_matrix')

    return render(request, 'assistant/matrix.html')
>>>>>>> main
