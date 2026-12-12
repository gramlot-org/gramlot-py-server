// Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
/**
 * The Kajenn ServerAdapter of a page whose site serves a login dialog.
 *
 * The transport is the one of the core ServerAdapter. When the answer to `main` is `not_authenticated`, the
 * adapter shows the login dialog of the site in a modal over the page and keeps the page URL. After a sign-in
 * the page loads again, once. Cancel closes the dialog: the session stays anonymous and a "Sign in" control stays
 * on the page. When the answer to `main` is `not_authorized`, the adapter shows "Access denied" with a "Sign out"
 * control. Every other answer, and every answer to other calls, reaches the page unchanged: no call is repeated.
 *
 * The dialog page posts `{type: "kajenn-login", status: "signed-in" | "cancelled"}` to this window. The adapter
 * accepts only a message of its own origin from the frame it opened.
 */
import {ServerAdapter} from '@gramlot/gramlot/page';

// The adapter writes the settings of the site here when it serves the module: {dialogUrl, logoutUrl}.
const SETTINGS = __KAJENN_LOGIN_SETTINGS__;

function refusal(request, answer) {
    let sent, received;
    try {
        sent = JSON.parse(request);
        received = JSON.parse(answer);
    } catch {
        return null;
    }
    if (sent?.contentType !== 'source' || sent?.name !== 'main') return null;
    const code = received?.error?.code;
    return code === 'not_authenticated' || code === 'not_authorized' ? code : null;
}

function panel(document, text, actionText, action) {
    const box = document.createElement('section');
    box.setAttribute('role', 'alert');
    box.className = 'kajenn-login-panel';
    box.style.cssText = 'max-width:28rem;margin:4rem auto;padding:1.5rem;font:inherit;text-align:center;';
    const message = document.createElement('p');
    message.textContent = text;
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = actionText;
    button.addEventListener('click', action);
    box.append(message, button);
    document.body.append(box);
    return box;
}

function openDialog(document) {
    const window = document.defaultView;
    const dialog = document.createElement('dialog');
    dialog.className = 'kajenn-login-dialog';
    dialog.setAttribute('aria-label', 'Sign in');
    dialog.style.cssText = 'padding:0;border:none;border-radius:12px;width:min(26rem,94vw);height:min(30rem,90vh);';
    const frame = document.createElement('iframe');
    frame.title = 'Sign in';
    frame.src = new URL(SETTINGS.dialogUrl + '?embedded=1', window.location.origin).href;
    frame.style.cssText = 'border:none;width:100%;height:100%;display:block;';
    dialog.append(frame);
    document.body.append(dialog);
    return new Promise(resolve => {
        let ready = false;
        const finish = status => {
            window.removeEventListener('message', listen);
            dialog.close();
            dialog.remove();
            resolve(status);
        };
        const listen = event => {
            if (event.origin !== window.location.origin || event.source !== frame.contentWindow) return;
            const status = event.data?.type === 'kajenn-login' ? event.data.status : null;
            if (status === 'ready') ready = true;
            if (status === 'signed-in' || status === 'cancelled') finish(status);
        };
        window.addEventListener('message', listen);
        // Once ready, only the frame knows whether a sign-in is already committing.
        dialog.addEventListener('cancel', event => {
            event.preventDefault();
            if (!ready) return finish('cancelled');
            frame.contentWindow.postMessage({type: 'kajenn-login', action: 'cancel'}, window.location.origin);
        });
        dialog.showModal();
    });
}

async function signIn(document) {
    for (;;) {
        const status = await openDialog(document);
        if (status === 'signed-in') {
            document.defaultView.location.reload();
            return;
        }
        // Cancelled: the session stays anonymous; the page offers the dialog again.
        await new Promise(resolve => {
            const box = panel(document, 'Sign in to open this page.', 'Sign in', () => { box.remove(); resolve(); });
        });
    }
}

async function signOut(document) {
    const window = document.defaultView;
    await window.fetch(SETTINGS.logoutUrl, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: '{}'});
    window.location.reload();
}

export default class KajennLoginAdapter extends ServerAdapter {
    createTransport(options) {
        const transport = super.createTransport(options);
        const {document} = options;
        const call = transport.call.bind(transport);
        transport.call = async (text, signal) => {
            const answer = await call(text, signal);
            const code = refusal(text, answer);
            if (code === 'not_authenticated') {
                signIn(document);
            } else if (code === 'not_authorized') {
                panel(document, 'Access denied: your account cannot open this page.', 'Sign out', () => signOut(document));
            }
            return answer;
        };
        return transport;
    }
}
