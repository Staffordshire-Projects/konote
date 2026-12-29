/* KoNote — unsaved work.
 *
 * Note forms keep a draft on the server, encrypted and visible only to its
 * author. Nothing typed about a participant is kept in the browser, so a
 * shared computer holds nothing after sign-out. A draft is deleted by the
 * server when the note is saved, never by this page.
 */
(function () {
    var AUTOSAVE_DELAY = 2000;   // after the last keystroke
    var RETRY_DELAY = 15000;     // while a draft cannot be saved
    var KN = window.KN || {};
    function t(key, fallback) { return KN[key] || fallback; }

    // Earlier versions kept drafts in the browser, readable after sign-out
    try {
        Object.keys(localStorage).forEach(function (key) {
            if (key.indexOf("KoNote_draft_") === 0) localStorage.removeItem(key);
        });
    } catch (e) { /* storage is off */ }

    // Collect form data into an object
    function collectFormData(form) {
        var data = {};
        var inputs = form.querySelectorAll("input, textarea, select");
        inputs.forEach(function (el) {
            // Skip CSRF token, submit buttons, and consent checkbox
            if (el.name === "csrfmiddlewaretoken" || el.type === "submit") return;
            if (el.name === "consent_confirmed") return; // Don't save consent - must be re-confirmed

            if (el.type === "checkbox") {
                // For checkboxes, store checked state with unique key
                var key = el.name || el.getAttribute("data-target-id");
                if (el.classList.contains("target-selector")) {
                    key = "target_selector_" + el.getAttribute("data-target-id");
                }
                data[key] = el.checked;
            } else if (el.type === "radio") {
                if (el.checked) {
                    data[el.name] = el.value;
                }
            } else {
                data[el.name] = el.value;
            }
        });
        return data;
    }

    // Restore form data from saved object
    function restoreFormData(form, data) {
        var inputs = form.querySelectorAll("input, textarea, select");
        inputs.forEach(function (el) {
            if (el.name === "csrfmiddlewaretoken" || el.type === "submit") return;
            if (el.name === "consent_confirmed") return;

            if (el.type === "checkbox") {
                var key = el.name || el.getAttribute("data-target-id");
                if (el.classList.contains("target-selector")) {
                    key = "target_selector_" + el.getAttribute("data-target-id");
                }
                if (data.hasOwnProperty(key)) {
                    el.checked = data[key];
                    // Trigger change event for target selectors to show/hide details
                    if (el.classList.contains("target-selector")) {
                        el.dispatchEvent(new Event("change"));
                    }
                }
            } else if (el.type === "radio") {
                if (data[el.name] === el.value) {
                    el.checked = true;
                    el.dispatchEvent(new Event("change"));
                }
            } else if (data.hasOwnProperty(el.name)) {
                el.value = data[el.name];
            }
        });
    }

    // Check if form data has meaningful content worth saving
    function hasContent(data) {
        for (var key in data) {
            if (!data.hasOwnProperty(key)) continue;
            var val = data[key];
            // Check for non-empty text values (ignore dates/dropdowns set to defaults)
            if (typeof val === "string" && val.trim() !== "" && key !== "session_date" && key !== "template") {
                return true;
            }
            // Check for checked target selectors
            if (key.startsWith("target_selector_") && val === true) {
                return true;
            }
        }
        return false;
    }

    // Format saved time for display
    function formatSavedTime(isoString) {
        try {
            var date = new Date(isoString);
            var now = new Date();
            var diffMs = now - date;
            var diffMins = Math.floor(diffMs / 60000);

            if (diffMins < 1) return t("justNow", "just now");
            if (diffMins === 1) return t("oneMinuteAgo", "1 minute ago");
            if (diffMins < 60) return t("minutesAgo", "{n} minutes ago").replace("{n}", diffMins);

            var diffHours = Math.floor(diffMins / 60);
            if (diffHours === 1) return t("oneHourAgo", "1 hour ago");
            if (diffHours < 24) return t("hoursAgo", "{n} hours ago").replace("{n}", diffHours);

            // Show date for older drafts
            return date.toLocaleDateString();
        } catch (e) {
            return t("earlier", "earlier");
        }
    }

    // Errors a person can act on. Anything else counts as "offline".
    function problem(kind) { var e = new Error(kind); e.kind = kind; return e; }

    function post(form, data) {
        return fetch(form.getAttribute("data-autosave"), {
            method: "POST",
            credentials: "same-origin",
            redirect: "manual",
            keepalive: true,
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": form.querySelector("[name=csrfmiddlewaretoken]").value
            },
            body: JSON.stringify({ user: Number(form.getAttribute("data-user")), data: data })
        });
    }

    // After signing in again in another tab, this page needs a new form token
    function renewToken(form) {
        return fetch(form.getAttribute("data-autosave"), { credentials: "same-origin", redirect: "manual" })
            .then(function (response) {
                if (!response.ok) throw problem("signedOut");
                return response.json();
            })
            .then(function (who) {
                if (String(who.user) !== form.getAttribute("data-user")) throw problem("otherUser");
                document.querySelectorAll("[name=csrfmiddlewaretoken]").forEach(function (el) {
                    el.value = who.token;
                });
            });
    }

    // Keep the draft on the server. data null deletes it.
    function send(form, data) {
        return post(form, data).then(function (response) {
            if (response.ok) return;
            if (response.status === 409) throw problem("otherUser");
            if (response.status >= 500 || response.status === 400) throw problem("offline");
            return renewToken(form).then(function () { return post(form, data); }).then(function (again) {
                if (!again.ok) throw problem("signedOut");
            });
        });
    }

    var MESSAGES = {
        offline: ["draftOffline", "Not saved: KoNote cannot be reached. Keep this page open. Your text is still here."],
        signedOut: ["draftSignedOut", "Not saved: you have been signed out. Keep this page open and sign in from a new tab. Then press Save again."],
        otherUser: ["draftOtherUser", "Not saved: someone else is signed in to KoNote in this browser. Copy your text before you close this page."]
    };

    function showStatus(text, isProblem) {
        var indicator = document.getElementById("autosave-status");
        if (!indicator) return;
        indicator.classList.toggle("draft-problem", !!isProblem);
        var place = indicator.querySelector(".status-text");
        if (place.textContent !== text) place.textContent = text;
    }

    function showProblem(error) {
        var message = MESSAGES[error.kind] || MESSAGES.offline;
        showStatus(t(message[0], message[1]), true);
    }

    function saveDraft(form) {
        var state = form._draft;
        clearTimeout(state.timer);
        var data = collectFormData(form);
        if (!state.dirty || state.submitting || !hasContent(data)) return Promise.resolve();
        state.dirty = false;
        return send(form, data).then(function () {
            showStatus(t("draftSaved", "Draft kept. Press Save when the note is finished."));
        }, function (error) {
            state.dirty = true;
            state.timer = setTimeout(function () { saveDraft(form).catch(function () {}); }, RETRY_DELAY);
            showProblem(error);
            throw error;
        });
    }

    // Put the draft back at once: if it were only offered, new typing would
    // replace it on the server.
    function restore(form, draft) {
        restoreFormData(form, draft);

        var banner = document.createElement("article");
        banner.className = "draft-recovery-banner";
        banner.setAttribute("role", "status");

        var text = document.createElement("p");
        var strong = document.createElement("strong");
        strong.textContent = t("draftRestored", "Draft restored");
        text.appendChild(strong);
        text.appendChild(document.createTextNode(" \u2014 " +
            t("unsavedWork", "You have unsaved work from {time}.").replace("{time}", formatSavedTime(draft._savedAt))));

        var discard = document.createElement("button");
        discard.type = "button";
        discard.className = "draft-discard outline secondary";
        discard.textContent = t("discard", "Discard");
        discard.addEventListener("click", function () {
            if (!window.confirm(t("discardConfirm", "Delete this draft? This cannot be undone."))) return;
            clearTimeout(form._draft.timer);
            send(form, null).then(function () {
                form._draft.submitting = true; // nothing left to lose
                window.location.replace(window.location.href);
            }, showProblem);
        });

        banner.appendChild(text);
        banner.appendChild(discard);
        form.parentNode.insertBefore(banner, form);
    }

    function releaseButtons(form) {
        form.querySelectorAll("[type=submit][aria-busy]").forEach(function (button) {
            button.removeAttribute("aria-busy");
            button.style.pointerEvents = "";
        });
    }

    function setupForm(form) {
        form._draft = { dirty: false, changed: false, submitting: false, timer: null };
        var state = form._draft;
        var saved = document.getElementById("saved-draft");
        if (saved) {
            var draft = JSON.parse(saved.textContent);
            if (hasContent(draft)) restore(form, draft);
        }

        function changed() {
            state.dirty = state.changed = true;
            clearTimeout(state.timer);
            state.timer = setTimeout(function () { saveDraft(form).catch(function () {}); }, AUTOSAVE_DELAY);
        }
        form.addEventListener("input", changed);
        form.addEventListener("change", changed);
        function saveNow() { saveDraft(form).catch(function () {}); }
        window.addEventListener("online", saveNow);
        document.addEventListener("visibilitychange", function () {
            if (document.visibilityState === "hidden") saveNow();
        });
        window.addEventListener("beforeunload", function (event) {
            if (state.changed && !state.submitting) {
                event.preventDefault();
                event.returnValue = ""; // Required for Chrome
            }
        });
        window.addEventListener("pageshow", function () { state.submitting = false; });
    }

    // Leave the page only when the server is there to receive the form.
    // Listening on document runs this after the form's own checks.
    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (event.defaultPrevented || (form.method || "").toLowerCase() !== "post") return;
        if (form._draft) {
            event.preventDefault();
            form._draft.dirty = true;
            saveDraft(form).then(function () {
                form._draft.submitting = true;
                form.submit();
            }, function () {
                releaseButtons(form);
            });
        } else if (!navigator.onLine && !form.matches("[hx-post], [hx-put], [hx-patch], [hx-delete]")) {
            event.preventDefault();
            releaseButtons(form);
            window.alert(t("formOffline", "Not saved: there is no connection. Keep this page open and try again when you are connected."));
        }
    });

    function setup() { document.querySelectorAll("form[data-autosave]").forEach(setupForm); }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup);
    else setup();
})();
