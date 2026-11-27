((page, saved) => {
    const grid = () => document.querySelector("#post-list .image-list");
    const root = document.scrollingElement;
    let restoring = Boolean(saved);
    let scheduled = 0;
    let last = "";
    let observer;
    let deadline;

    function scroller() {
        for (let box = grid()?.parentElement; box && box !== root; box = box.parentElement) {
            if (box.scrollHeight > box.clientHeight && /^(auto|scroll|overlay)$/.test(getComputedStyle(box).overflowY))
                return box;
        }
        return root;
    }

    function postId(link) {
        return Number(new URL(link.href).searchParams.get("id"));
    }

    function remember() {
        if (restoring) return;
        const box = scroller();
        const top = box === root ? 0 : box.getBoundingClientRect().top;
        let post = 0;
        let offset = 0;
        for (const link of grid()?.querySelectorAll(".thumb a[href]") ?? []) {
            const rect = link.getBoundingClientRect();
            if (rect.height && rect.bottom > top && rect.top < top + box.clientHeight) {
                post = postId(link);
                if (post > 0) {
                    offset = rect.top - top;
                    break;
                }
            }
        }
        const point = { Page: page, X: box.scrollLeft, Y: box.scrollTop, Post: post, Offset: offset };
        const signature = JSON.stringify(point);
        if (signature !== last) {
            last = signature;
            window.chrome.webview.postMessage(point);
        }
    }

    function restore() {
        if (!restoring) return;
        const box = scroller();
        const top = box === root ? 0 : box.getBoundingClientRect().top;
        let y = saved.Y;
        if (saved.Post > 0) {
            for (const link of grid()?.querySelectorAll(".thumb a[href]") ?? []) {
                if (postId(link) !== saved.Post) continue;
                const rect = link.getBoundingClientRect();
                if (rect.height)
                    y = box.scrollTop + rect.top - top - saved.Offset;
                break;
            }
        }
        box.scrollTo({ left: saved.X, top: y, behavior: "instant" });
    }

    function stopRestoring() {
        restoring = false;
        observer?.disconnect();
        clearTimeout(deadline);
    }

    window.addEventListener("scroll", () => {
        if (restoring || scheduled) return;
        scheduled = setTimeout(() => {
            scheduled = 0;
            remember();
        }, 75);
    }, { capture: true, passive: true });
    for (const event of ["wheel", "touchstart", "pointerdown", "keydown"])
        window.addEventListener(event, stopRestoring, { capture: true, passive: true });
    document.addEventListener("click", remember, true);
    window.addEventListener("pagehide", remember);
    if (restoring) {
        observer = new ResizeObserver(restore);
        observer.observe(root);
        if (grid()) observer.observe(grid());
        window.addEventListener("load", restore, { once: true });
        restore();
        deadline = setTimeout(() => {
            restore();
            stopRestoring();
        }, 2500);
    }
})
