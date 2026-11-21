(function (root) {
  function editableTarget(target) {
    for (let element = target; element; element = element.parentElement || element.parentNode) {
      const tag = String(element.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
      if (element.isContentEditable) return true;
      const editable = element.getAttribute && element.getAttribute("contenteditable");
      if (editable != null && String(editable).toLowerCase() !== "false") return true;
    }
    return false;
  }

  function updateButtons(undoButton, redoButton, availability, busy) {
    undoButton.disabled = !!busy || !availability.can_undo;
    redoButton.disabled = !!busy || !availability.can_redo;
  }

  function bindShortcuts(options) {
    const onKeyDown = (event) => {
      if (event.altKey || editableTarget(event.target) || options.isBusy()) return;
      const key = String(event.key || "").toLowerCase();
      const command = event.ctrlKey || event.metaKey;
      let action = null;
      if (command && key === "z") action = event.shiftKey ? "redo" : "undo";
      else if (event.ctrlKey && !event.metaKey && key === "y") action = "redo";
      if (!action) return;
      const available = action === "undo" ? options.canUndo() : options.canRedo();
      if (!available) return;
      event.preventDefault();
      options[action]();
    };
    options.document.addEventListener("keydown", onKeyDown);
    return () => options.document.removeEventListener("keydown", onKeyDown);
  }

  root.WorkbenchHistory = Object.freeze({ updateButtons, bindShortcuts });
})(window);
