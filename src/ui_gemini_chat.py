"""
ui_gemini_chat.py
=================
Mini Google Gemini Chatbot UI:
- Left history rail (+ New Chat, session list with load & delete)
- Role pill switcher (Người dân dễ hiểu / Chuyên gia - Bác sĩ)
- 4 quick suggestion chips
- Streaming bubbles (User right teal, Gemini ✦ left crisp card)
- Automatic 115 Emergency Alert banner on severe clinical symptoms
- Inline pill prompt bar (does not overlap other page sections)
"""
from __future__ import annotations

import datetime
import html
import uuid
from typing import Any, Dict, List

import streamlit as st
import streamlit.components.v1 as components

try:
    from .chatbot import gemini_chat_engine
    from .chatbot.gemini_chat_engine import (
        CONFIRMATION_PROMPT,
        DECLINE_RESPONSE,
        GeminiChatEngine,
        _SEVERE_PATIENT_SIGNS,
        is_confirmation_reply,
    )
    from . import gis_decision_service, kaf_layout
except ImportError:
    from chatbot import gemini_chat_engine
    from chatbot.gemini_chat_engine import (
        CONFIRMATION_PROMPT,
        DECLINE_RESPONSE,
        GeminiChatEngine,
        _SEVERE_PATIENT_SIGNS,
        is_confirmation_reply,
    )
    import gis_decision_service
    import kaf_layout


_SUGGESTION_CHIPS = [
    ("🤒 Sốt cao ngày thứ 3, theo dõi gì?", "Tôi đang bị sốt cao liên tục đến ngày thứ 3 nghi sốt xuất huyết, cần theo dõi những gì tại nhà?"),
    ("🚨 Dấu hiệu phải đi viện ngay", "Những dấu hiệu nguy hiểm nào của sốt xuất huyết cần gọi cấp cứu 115 hoặc đi bệnh viện ngay?"),
    ("💊 Uống thuốc hạ sốt gì an toàn?", "Người nghi mắc sốt xuất huyết nên uống thuốc gì để hạ sốt an toàn và cần tránh thuốc nào?"),
    ("🦟 Cách diệt lăng quăng hiệu quả", "Hướng dẫn các bước diệt lăng quăng, bọ gậy và phòng muỗi vằn đốt quanh nhà hàng tuần."),
]


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _has_severe_signs(text: str) -> bool:
    low = (text or "").lower()
    if any(kw in low for kw in _SEVERE_PATIENT_SIGNS):
        return True
    return "CẢNH BÁO NGUY HIỂM" in (text or "") or "115" in (text or "") and "trụy mạch" in low


def _init_gemini_sessions() -> Dict[str, Dict[str, Any]]:
    """Ensure multi-session chat history dict exists and has at least one active session."""
    if "gemini_sessions" not in st.session_state or not isinstance(st.session_state["gemini_sessions"], dict):
        sid = str(uuid.uuid4())[:8]
        st.session_state["gemini_sessions"] = {
            sid: {
                "id": sid,
                "title": "Cuộc trò chuyện mới",
                "created_at": datetime.datetime.now().strftime("%H:%M %d/%m"),
                "role_mode": "public",
                "messages": [],
                "pending_query": None,
            }
        }
        st.session_state["gemini_active_sid"] = sid

    sessions = st.session_state["gemini_sessions"]
    active_sid = st.session_state.get("gemini_active_sid")
    if not active_sid or active_sid not in sessions:
        active_sid = next(iter(sessions.keys()))
        st.session_state["gemini_active_sid"] = active_sid
    return sessions


def _create_new_session(role_mode: str = "public") -> str:
    sessions = _init_gemini_sessions()
    sid = str(uuid.uuid4())[:8]
    sessions[sid] = {
        "id": sid,
        "title": "Cuộc trò chuyện mới",
        "created_at": datetime.datetime.now().strftime("%H:%M %d/%m"),
        "role_mode": role_mode,
        "messages": [],
        "pending_query": None,
    }
    st.session_state["gemini_active_sid"] = sid
    return sid


def _execute_query_into_session(session: Dict[str, Any], user_query: str) -> None:
    """Process a user prompt (or confirmation reply) using GeminiChatEngine cleanly."""
    clean_q = (user_query or "").strip()
    if not clean_q:
        return

    engine = GeminiChatEngine()
    role_param = "Bác sĩ" if session.get("role_mode") == "doctor" else "Người dân"
    history = list(session.get("messages", []))
    session["messages"].append({"role": "user", "content": clean_q})

    # Set short conversation title from first user message
    if session.get("title") == "Cuộc trò chuyện mới":
        session["title"] = clean_q[:34] + ("…" if len(clean_q) > 34 else "")

    pending = session.get("pending_query")
    confirmed = False
    actual_query = clean_q

    if pending:
        reply_flag = is_confirmation_reply(clean_q)
        if reply_flag == "yes":
            actual_query = pending
            confirmed = True
            session["pending_query"] = None
        elif reply_flag == "no":
            session["pending_query"] = None
            session["messages"].append({"role": "assistant", "content": DECLINE_RESPONSE})
            return
        else:
            session["pending_query"] = None

    with st.spinner("✦ Gemini đang tra cứu & phân tích câu trả lời..."):
        chunks = list(
            engine.process_query_stream(
                query=actual_query,
                role=role_param,
                chat_history=history,
                confirmed=confirmed,
            )
        )
        answer = "".join(chunks)

    if answer == CONFIRMATION_PROMPT:
        session["pending_query"] = actual_query

    if _has_severe_signs(actual_query) and gemini_chat_engine._EMERGENCY_MSG not in answer:
        answer = answer + gemini_chat_engine._EMERGENCY_MSG

    session["messages"].append(
        {
            "role": "assistant",
            "content": answer,
            "is_emergency": _has_severe_signs(actual_query) or _has_severe_signs(answer),
        }
    )


def render_mini_gemini_section(assistant_container, *, is_officer: bool = False) -> None:
    """Render the Mini Google Gemini Chatbot workspace inside section container."""
    sessions = _init_gemini_sessions()
    active_sid = st.session_state["gemini_active_sid"]
    current = sessions[active_sid]

    with assistant_container:
        st.markdown('<div id="sec-tro-ly"></div>', unsafe_allow_html=True)
        kaf_layout.render_section_header(
            "3B",
            "Trợ lý AI — Mini Google Gemini Sốt Xuất Huyết",
            "Hỏi đáp trực quan, có lịch sử cuộc trò chuyện, gợi ý nhanh và cảnh báo gọi 115 tự động.",
            anchor="sec-tro-ly-head",
        )

        pending_gis = st.session_state.pop("pending_gis_ai_query", None)
        if isinstance(pending_gis, dict) and pending_gis:
            role_mode = "doctor" if is_officer else "public"
            gis_title, gis_prompt = gis_decision_service.build_gis_ai_prompt(pending_gis, role_mode=role_mode)
            new_sid = _create_new_session(role_mode=role_mode)
            sessions[new_sid]["title"] = gis_title
            active_sid = new_sid
            current = sessions[active_sid]
            _execute_query_into_session(current, gis_prompt)
            st.session_state["_scroll_to_gemini"] = True

        if st.session_state.pop("_scroll_to_gemini", False):
            components.html(
                """
                <script>
                  setTimeout(function() {
                    try {
                      var el = window.parent.document.getElementById("sec-tro-ly");
                      if (el && el.scrollIntoView) {
                        el.scrollIntoView({ behavior: "smooth", block: "start" });
                      }
                    } catch (_) {}
                  }, 120);
                </script>
                """,
                height=0,
            )

        # Toggle history rail cleanly on mobile / compact screens
        show_history = bool(st.session_state.get("gemini_show_history", True))

        if show_history:
            col_rail, col_canvas = st.columns([1.45, 3.55], gap="medium")
        else:
            col_rail = None
            col_canvas = st.container()

        if col_rail is not None:
            with col_rail:
                with st.container(key="gemini_history_rail"):
                    if st.button("➕ Cuộc trò chuyện mới", key="gem_btn_new_chat", type="primary", use_container_width=True):
                        _create_new_session(current.get("role_mode", "public"))
                        st.rerun()

                    st.markdown(
                        "<div style='font-size:14px;font-weight:800;color:#475569;margin:12px 0 6px 0;'>"
                        "🕒 Lịch sử câu hỏi</div>",
                        unsafe_allow_html=True,
                    )

                    ordered_sids = list(reversed(list(sessions.keys())))
                    for sid in ordered_sids[:12]:
                        s_obj = sessions[sid]
                        is_curr = sid == active_sid
                        s_row1, s_row2 = st.columns([4.0, 1.0], gap="small")
                        with s_row1:
                            lbl = ("💬 " if is_curr else "🗨️ ") + s_obj.get("title", "Trò chuyện")
                            if st.button(
                                lbl,
                                key=f"gem_load_{sid}",
                                type="primary" if is_curr else "secondary",
                                use_container_width=True,
                            ):
                                st.session_state["gemini_active_sid"] = sid
                                st.rerun()
                        with s_row2:
                            if len(sessions) > 1 and st.button("🗑️", key=f"gem_del_{sid}", help="Xóa cuộc trò chuyện này", use_container_width=True):
                                del sessions[sid]
                                st.session_state["gemini_active_sid"] = next(reversed(list(sessions.keys())))
                                st.rerun()

        with col_canvas:
            with st.container(key="gemini_chat_canvas"):
                # Header Row: Gemini title + History Drawer toggle + Role Pill Switcher
                h1, h2, h3 = st.columns([2.4, 1.6, 1.2], gap="small")
                with h1:
                    st.markdown(
                        """
                        <div class="gemini-header-row" style="border-bottom:none;margin-bottom:0;padding-bottom:0;">
                          <div>
                            <span class="gemini-spark">✦ Gemini Y tế</span>
                            <div style="font-size:14px;color:#475569;">Giải đáp dựa trên Google Gemini + Tìm kiếm y khoa</div>
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with h2:
                    role_choice = st.radio(
                        "Chế độ trả lời",
                        ["👤 Người dân", "🩺 Bác sĩ"],
                        index=1 if current.get("role_mode") == "doctor" else 0,
                        horizontal=True,
                        key=f"gem_role_switch_{active_sid}",
                        label_visibility="collapsed",
                    )
                    current["role_mode"] = "doctor" if "Bác sĩ" in role_choice else "public"
                with h3:
                    rail_lbl = "🙈 Ẩn lịch sử" if show_history else "📜 Hiện lịch sử"
                    if st.button(rail_lbl, key="gem_toggle_rail", use_container_width=True):
                        st.session_state["gemini_show_history"] = not show_history
                        st.rerun()

                st.markdown("<hr style='margin:8px 0 12px 0;border-color:#E2E8F0;'/>", unsafe_allow_html=True)

                # 4 Gemini Suggestion Chips
                st.markdown("<div style='font-size:14px;font-weight:700;color:#475569;margin-bottom:6px;'>✨ Gợi ý câu hỏi nhanh:</div>", unsafe_allow_html=True)
                chip_cols = st.columns(4, gap="small")
                for idx, (short_lbl, full_prompt) in enumerate(_SUGGESTION_CHIPS):
                    with chip_cols[idx]:
                        if st.button(short_lbl, key=f"gem_chip_{idx}_{active_sid}", use_container_width=True):
                            st.session_state["gemini_queued_prompt"] = full_prompt
                            st.rerun()

                # Execute queued suggestion click if any
                queued = st.session_state.pop("gemini_queued_prompt", None)
                if queued:
                    _execute_query_into_session(current, queued)

                # Render Conversation Area
                msgs: List[Dict[str, Any]] = list(current.get("messages", []))
                if not msgs:
                    st.markdown(
                        """
                        <div style="background:#F8FAFC;border:1px dashed #94A3B8;border-radius:16px;padding:22px;text-align:center;margin:14px 0;">
                          <div style="font-size:28px;color:#0F6E66;">✦</div>
                          <div style="font-size:20px;font-weight:800;color:#0F172A;margin:4px 0;">Xin chào! Tôi là Trợ lý Gemini Sốt Xuất Huyết</div>
                          <div style="font-size:16px;color:#475569;">Chọn một gợi ý nhanh phía trên hoặc nhập triệu chứng, câu hỏi vào khung bên dưới.</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                else:
                    for m in msgs:
                        if m.get("role") == "user":
                            st.markdown(
                                f'<div class="gemini-bubble-user">👤 {_esc(m.get("content", ""))}</div>',
                                unsafe_allow_html=True,
                            )
                        else:
                            with st.container():
                                st.markdown('<div class="gemini-bubble-model"><strong>✦ Gemini Y tế:</strong></div>', unsafe_allow_html=True)
                                st.markdown(m.get("content", ""))
                                if m.get("is_emergency") or _has_severe_signs(m.get("content", "")):
                                    st.markdown(
                                        """
                                        <div class="gemini-115-alert">
                                          <div>
                                            <strong style="color:#B91C1C;font-size:17px;">🚨 Phát hiện dấu hiệu cảnh báo nặng!</strong>
                                            <div style="font-size:15px;color:#7F1D1D;">Cần đưa người bệnh đến cơ sở y tế hoặc gọi cấp cứu ngay.</div>
                                          </div>
                                          <a class="dw-call-115-btn" style="width:auto;min-width:170px;" href="tel:115">📞 Gọi 115 ngay</a>
                                        </div>
                                        """,
                                        unsafe_allow_html=True,
                                    )

                # Inline Pill Prompt Input Bar (kept strictly inside Gemini Box)
                with st.form(f"gemini_prompt_form_{active_sid}", clear_on_submit=True):
                    p_in, p_btn = st.columns([4.3, 1.1], gap="small")
                    with p_in:
                        user_input = st.text_input(
                            "Đặt câu hỏi cho Gemini",
                            placeholder="Nhập câu hỏi về sốt xuất huyết, thuốc hạ sốt, xét nghiệm tiểu cầu...",
                            label_visibility="collapsed",
                        )
                    with p_btn:
                        sent = st.form_submit_button("Gửi ✦", type="primary", use_container_width=True)
                    if sent and (user_input or "").strip():
                        _execute_query_into_session(current, user_input)
                        st.rerun()
