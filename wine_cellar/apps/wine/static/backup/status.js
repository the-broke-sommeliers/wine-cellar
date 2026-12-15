document.querySelectorAll("[data-backup-status]").forEach((element) => {
  const poll = async () => {
    try {
      const response = await fetch(element.dataset.backupStatus, {
        cache: "no-store",
        credentials: "same-origin",
        headers: element.dataset.statusToken
          ? { "X-Backup-Status-Token": element.dataset.statusToken }
          : {},
      });
      if (!response.ok) throw new Error(`Status request failed: ${response.status}`);
      const result = await response.json();
      element.textContent = result.status;
      if (result.download_url && result.archive) {
        const cell = element.closest("tr").querySelector("[data-backup-result]");
        const link = document.createElement("a");
        link.href = result.download_url;
        link.textContent = cell.dataset.downloadLabel;
        cell.appendChild(link);

        const list = document.querySelector("[data-backup-list]");
        if (![...list.querySelectorAll("a")].some((item) => item.href === link.href)) {
          const item = document.createElement("li");
          const archiveLink = link.cloneNode();
          archiveLink.textContent = result.archive;
          item.appendChild(archiveLink);
          list.prepend(item);
        }
        list.hidden = false;
        document.querySelector("[data-backup-empty]").hidden = true;
      }
      if (!["queued", "running"].includes(result.status)) {
        // Inspection and restore results are rendered server-side.
        if (!result.download_url) window.location.assign(element.dataset.backupIndex);
        return;
      }
    } catch (error) {
      element.textContent = element.dataset.statusError;
      console.error("Could not check backup status:", error);
    }
    window.setTimeout(poll, 3000);
  };
  window.setTimeout(poll, 1000);
});
