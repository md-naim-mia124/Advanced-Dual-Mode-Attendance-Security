# app.py

"""
Primary Application Entry Point
Bootstraps the Streamlit server framework, establishes core database prerequisites, 
mounts background asynchronous schedulers, and manages the Role-Based Access Control (RBAC) 
gateway intercept.
"""

import streamlit as st
import os
import core.database
from core.database import init_all
from config.settings import DEFAULT_CONFIG, RBAC_USERS
from core.scheduler import start_scheduler

# Trace logs ensuring environment variables are securely mapped
print("Process Log: Main application module initializing.")
print(f"Process Log: Current operational directory established as: {os.getcwd()}")

# The set_page_config command must be sequentially executed before any other Streamlit component
st.set_page_config(page_title="Attendance + Security (Advanced+)", page_icon="🛡️", layout="wide")

# --- Default State Configuration ---
st.session_state.setdefault("config", DEFAULT_CONFIG.copy())
st.session_state.setdefault("auth", {"role": None, "user": None})
st.session_state.setdefault("_app_initialized", False)

# --- Subsystem Initialization ---
if not st.session_state._app_initialized:
    print("Process Log: Bootstrapping database structures via init_all().")
    init_all()
    start_scheduler()
    st.session_state._app_initialized = True
    print("Process Log: Bootstrap cycle complete.")
else:
    print("Process Log: Core modules already initialized, bypassing bootstrap routine.")


# --- Authentication Framework ---
def login_form():
    """Generates the main system intercept form for credential validation."""
    st.title("🔐 Authentication Gateway")
    user = st.text_input("Username")
    pw = st.text_input("Password", type="password")
    
    if st.button("Authenticate"):
        if user in RBAC_USERS and RBAC_USERS[user]["password"] == pw:
            st.session_state["auth"] = {"role": RBAC_USERS[user]["role"], "user": user}
            st.rerun()
        else:
            st.error("Validation Failed: Invalid credentials supplied.")

# Intercept sequence halts application mapping until a verified state exists
if not st.session_state["auth"]["role"]:
    login_form()
    st.stop() 
    
# --- Validated Environment Configuration ---
role = st.session_state["auth"]["role"]

st.sidebar.success(f"Connection Secure: Logged in as {role}")

# --- Primary Landing Content ---
st.title("🏠 Administrative Dashboard")

st.caption("Build v1.2.1-full • Scheduled Events: Reindex 02:00 | Retention 02:15 | Automated Digest 19:00")