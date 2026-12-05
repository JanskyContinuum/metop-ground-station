"use strict";
(() => {
    const fileInput = document.getElementById("tle-file");
    const text = document.getElementById("tle-text");
    const status = document.getElementById("tle-file-status");
    const submit = document.getElementById("tle-import-submit");
    const unavailable = submit.disabled;
    let revision = 0;
    fileInput.disabled = false;
    fileInput.addEventListener("change", async () => {
        const current = ++revision;
        const file = fileInput.files[0];
        if (!file) {
            submit.disabled = unavailable;
            status.textContent = "No file selected. You can paste TLE text below.";
            return;
        }
        submit.disabled = true;
        status.textContent = "Reading file…";
        try {
            if (file.size > 256 * 1024) throw new Error("File exceeds the 256 KiB limit.");
            const contents = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
            if (current !== revision) return;
            text.value = contents;
            status.textContent = `${file.name} loaded for review. Click Import TLE to save it on the station.`;
        } catch (error) {
            if (current !== revision) return;
            status.textContent = `${error.message} Previous text has been kept.`;
        } finally {
            if (current === revision) submit.disabled = unavailable;
        }
    });
})();
