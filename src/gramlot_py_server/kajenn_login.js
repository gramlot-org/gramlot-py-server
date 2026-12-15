// Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
/**
 * The Kajenn ServerAdapter of a page whose site serves a login dialog.
 *
 * The transport is the one of the core ServerAdapter. When the answer to `main` is `not_authenticated`, the
 * adapter holds that answer: the page build waits. It shows the login dialog of the site in a modal over the
 * page and keeps the page URL. After a sign-in it sends the same `main` call again and the build continues with
 * the new answer. Cancel closes the dialog and shows a "Sign in" control; the build keeps waiting. When the
 * answer to `main` is `not_authorized`, the adapter shows "Access denied" with a "Sign out" control. Every other
 * answer, and every answer to other calls, reaches the page unchanged: only `main` is sent again.
 *
 * While main is pending Gramlot hides the body and disables pointer events on it. The modal and the retry
 * panel use the browser's top layer and explicitly accept clicks. Only Gramlot reveals the rest of the page.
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
        received = JSON.parse(answer.split('\n', 1)[0]);
    } catch {
        return null;
    }
    if (sent?.contentType !== 'source' || sent?.name !== 'main') return null;
    const code = received?.__envelope?.error?.code;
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
    dialog.style.cssText = 'pointer-events:auto;padding:0;border:1px solid rgba(128,128,128,.4);border-radius:12px;'
        + 'box-shadow:0 16px 48px rgba(0,0,0,.55);width:min(26rem,94vw);height:min(34rem,90vh);';
    const frame = document.createElement('iframe');
    frame.title = 'Sign in';
    const target = new URL(SETTINGS.dialogUrl, window.location.origin);
    target.searchParams.set('embedded', '1');
    target.searchParams.set('next', window.location.pathname + window.location.search);
    frame.src = target.href;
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
        if (await openDialog(document) === 'signed-in') return;
        // Cancelled: the session stays anonymous; the build waits until the user asks for the dialog again.
        await new Promise(resolve => {
            const box = panel(document, 'Sign in to open this page.', 'Sign in', () => { box.remove(); resolve(); });
            box.popover = 'manual';
            box.style.margin = 'auto';
            box.style.pointerEvents = 'auto';
            box.showPopover();
            box.querySelector('button').focus();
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
            let answer = await call(text, signal);
            let code = refusal(text, answer);
            while (code === 'not_authenticated') {
                await signIn(document);
                answer = await call(text, signal);
                code = refusal(text, answer);
            }
            if (code === 'not_authorized') {
                panel(document, 'Access denied: your account cannot open this page.', 'Sign out', () => signOut(document));
            }
            return answer;
        };
        return transport;
    }
}
