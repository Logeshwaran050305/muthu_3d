(() => {
  const section = document.body.dataset.section;
  const toast = document.querySelector("#admin-toast");
  let toastTimer;

  function notify(message, type = "success") {
    if (!toast) return;
    toast.textContent = message;
    toast.className = `toast toast-visible toast-${type}`;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toast.classList.remove("toast-visible");
    }, 3200);
  }

  async function request(url, options = {}) {
    const headers = {
      ...(options.headers || {}),
      "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "",
    };
    if (!(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
    const response = await fetch(url, {
      ...options,
      headers,
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || Object.values(result.errors || {})[0] || "Something went wrong. Please try again.");
    return result;
  }

  async function uploadSiteImage(file) {
    const upload = new FormData();
    upload.append("image", file);
    return request("/admin/api/site-image", { method: "POST", body: upload });
  }

  const menuButton = document.querySelector("#admin-menu-toggle");
  const sidebar = document.querySelector("#admin-sidebar");
  if (menuButton && sidebar) {
    menuButton.addEventListener("click", () => {
      const open = menuButton.getAttribute("aria-expanded") !== "true";
      menuButton.setAttribute("aria-expanded", String(open));
      sidebar.classList.toggle("sidebar-open", open);
    });
  }

  if (section === "bookings") {
    const body = document.querySelector("#bookings-body");
    const search = document.querySelector("#booking-search");
    const status = document.querySelector("#status-filter");
    const sort = document.querySelector("#sort-filter");
    let searchTimer;

    async function loadBookings() {
      body.innerHTML = '<tr><td class="empty-cell" colspan="8">Loading bookings…</td></tr>';
      const params = new URLSearchParams({ search: search.value, status: status.value, sort: sort.value });
      try {
        const bookings = await request(`/admin/api/bookings?${params}`);
        if (!bookings.length) {
          body.innerHTML = '<tr><td class="empty-cell" colspan="8"><strong>No bookings found</strong><span>Try adjusting your search or filters.</span></td></tr>';
          return;
        }
        body.innerHTML = bookings.map((item) => `
          <tr>
            <td class="booking-reference">${escapeHtml(item.id)}</td>
            <td>${escapeHtml(item.phone)}</td>
            <td>${escapeHtml(item.service)}</td>
            <td>${formatDate(item.date)}</td><td>${escapeHtml(item.time)}</td>
            <td><div class="amount-editor"><input class="amount-input" type="number" min="0" step="0.01" value="${Number(item.amount).toFixed(2)}" aria-label="Final amount for ${escapeHtml(item.id)}" ${item.status === "completed" ? "disabled" : ""}><button class="save-amount" type="button" data-booking="${escapeHtml(item.id)}" ${item.status === "completed" ? "disabled" : ""}>Save</button></div></td>
            <td><span class="status status-${escapeHtml(item.status)}">${escapeHtml(item.status)}</span></td>
            <td><label class="sr-only" for="status-${escapeHtml(item.id)}">Update status for ${escapeHtml(item.id)}</label>
              <select id="status-${escapeHtml(item.id)}" class="booking-action" data-booking="${escapeHtml(item.id)}">
                ${["pending", "confirmed", "completed", "cancelled"].map((choice) => `<option value="${choice}" ${choice === item.status ? "selected" : ""}>${choice.charAt(0).toUpperCase() + choice.slice(1)}</option>`).join("")}
              </select>
            </td>
          </tr>`).join("");
      } catch (error) {
        body.innerHTML = `<tr><td class="empty-cell error-cell" colspan="8">${escapeHtml(error.message)}</td></tr>`;
      }
    }

    body.addEventListener("change", async (event) => {
      const select = event.target.closest(".booking-action");
      if (!select) return;
      const next = select.value;
      if (next === "completed" && !window.confirm("Mark this booking completed? Its income will be recorded once.")) {
        await loadBookings();
        return;
      }
      select.disabled = true;
      try {
        await request(`/admin/api/bookings/${encodeURIComponent(select.dataset.booking)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: next }),
        });
        notify("Booking status updated.");
        await loadBookings();
      } catch (error) {
        notify(error.message, "error");
        await loadBookings();
      }
    });
    body.addEventListener("click", async (event) => {
      const button = event.target.closest(".save-amount");
      if (!button) return;
      const input = button.closest("tr").querySelector(".amount-input");
      button.disabled = true;
      try {
        await request(`/admin/api/bookings/${encodeURIComponent(button.dataset.booking)}`, {
          method: "PATCH",
          body: JSON.stringify({ amount: input.value }),
        });
        notify("Booking amount saved.");
        await loadBookings();
      } catch (error) {
        notify(error.message, "error");
        button.disabled = false;
      }
    });
    search.addEventListener("input", () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(loadBookings, 250);
    });
    status.addEventListener("change", loadBookings);
    sort.addEventListener("change", loadBookings);
    loadBookings();
  }

  if (section === "services") {
    const serviceFormPanel = document.querySelector("#service-form-panel");
    const serviceForm = document.querySelector("#service-form");
    const newServiceImageUrl = document.querySelector("#new-service-image-url");
    const newServiceImageFile = document.querySelector("#new-service-image-file");
    document.querySelector("#open-service-form").addEventListener("click", () => {
      serviceFormPanel.hidden = false;
      serviceForm.querySelector('[name="name"]').focus();
    });
    document.querySelector("#close-service-form").addEventListener("click", () => {
      serviceFormPanel.hidden = true;
    });
    newServiceImageFile.addEventListener("change", async () => {
      const file = newServiceImageFile.files[0];
      if (!file) return;
      const message = document.querySelector("#service-form-message");
      message.textContent = "Uploading service photo…";
      message.className = "form-message";
      try {
        const result = await uploadSiteImage(file);
        newServiceImageUrl.value = result.image_url;
        message.textContent = "Photo uploaded. It will be saved when you add the service.";
        message.className = "form-message message-success";
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      } finally {
        newServiceImageFile.value = "";
      }
    });
    serviceForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = document.querySelector("#service-form-message");
      const button = serviceForm.querySelector('[type="submit"]');
      const data = Object.fromEntries(new FormData(serviceForm));
      data.active = serviceForm.elements.active.checked;
      button.disabled = true;
      message.textContent = "";
      try {
        await request("/admin/api/services", {
          method: "POST",
          body: JSON.stringify(data),
        });
        notify("Workshop service added.");
        window.location.reload();
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      } finally {
        button.disabled = false;
      }
    });

    document.querySelectorAll(".save-service").forEach((button) => {
      button.addEventListener("click", async () => {
        const row = button.closest("tr");
        button.disabled = true;
        try {
          await request(`/admin/api/services/${row.dataset.serviceId}`, {
            method: "POST",
            body: JSON.stringify({
              price: row.querySelector(".inline-price").value,
              active: row.querySelector(".service-active").checked,
            }),
          });
          row.querySelector(".toggle-control small").textContent = row.querySelector(".service-active").checked ? "Active" : "Hidden";
          notify("Service details saved.");
        } catch (error) {
          notify(error.message, "error");
        } finally {
          button.disabled = false;
        }
      });
    });
    document.querySelectorAll(".save-service-image").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".service-image-card");
        const imageUrl = card.querySelector(".service-image-url").value.trim();
        const message = card.querySelector(".service-image-message");
        button.disabled = true;
        try {
          const result = await request(`/admin/api/services/${card.dataset.serviceId}/image`, {
            method: "POST",
            body: JSON.stringify({ image_url: imageUrl }),
          });
          card.querySelector(".service-image-preview").src = result.image_url;
          message.textContent = "Service image saved.";
          message.className = "form-message service-image-message message-success";
          notify("Booking service image updated.");
        } catch (error) {
          message.textContent = error.message;
          message.className = "form-message service-image-message message-error";
        } finally {
          button.disabled = false;
        }
      });
    });
    document.querySelectorAll(".service-image-file").forEach((input) => {
      input.addEventListener("change", async () => {
        const file = input.files[0];
        if (!file) return;
        const card = input.closest(".service-image-card");
        const message = card.querySelector(".service-image-message");
        message.textContent = "Uploading and saving image…";
        message.className = "form-message service-image-message";
        try {
          const uploaded = await uploadSiteImage(file);
          const result = await request(`/admin/api/services/${card.dataset.serviceId}/image`, {
            method: "POST",
            body: JSON.stringify({ image_url: uploaded.image_url }),
          });
          card.querySelector(".service-image-url").value = result.image_url;
          card.querySelector(".service-image-preview").src = result.image_url;
          message.textContent = "Uploaded and saved. Refresh the customer website to view it.";
          message.className = "form-message service-image-message message-success";
          notify("Booking service image updated.");
        } catch (error) {
          message.textContent = error.message;
          message.className = "form-message service-image-message message-error";
        } finally {
          input.value = "";
        }
      });
    });
  }

  if (section === "expenses") {
    const panel = document.querySelector("#expense-form-panel");
    document.querySelector("#open-expense-form").addEventListener("click", () => {
      panel.hidden = false;
      panel.querySelector("input").focus();
    });
    document.querySelector("#close-expense-form").addEventListener("click", () => { panel.hidden = true; });
    const form = document.querySelector("#expense-form");
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = document.querySelector("#expense-message");
      const button = form.querySelector('[type="submit"]');
      button.disabled = true;
      message.textContent = "";
      try {
        await request("/admin/api/expenses", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(form))) });
        notify("Expense saved.");
        window.location.reload();
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      } finally {
        button.disabled = false;
      }
    });
  }

  if (section === "settings") {
    const form = document.querySelector("#settings-form");
    const logoUrl = document.querySelector("#logo-url");
    const logoFile = document.querySelector("#logo-file");
    const logoPreview = document.querySelector("#logo-preview");
    const logoPreviewWrap = document.querySelector("#logo-preview-wrap");
    const logoUploadMessage = document.querySelector("#logo-upload-message");
    const heroImageUrl = document.querySelector("#hero-image-url");
    const heroImageFile = document.querySelector("#hero-image-file");
    const heroImageMessage = document.querySelector("#hero-image-message");
    const galleryList = document.querySelector("#gallery-image-list");
    const addGalleryButton = document.querySelector("#add-gallery-image");

    async function uploadImageInto(file, input, message) {
      message.textContent = "Uploading image…";
      message.className = "form-message";
      try {
        const result = await uploadSiteImage(file);
        input.value = result.image_url;
        message.textContent = "Image uploaded. Save website details to apply it.";
        message.className = "form-message message-success";
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      }
    }

    function bindGalleryRow(row) {
      row.querySelector(".remove-gallery-image").addEventListener("click", () => row.remove());
      row.querySelector(".gallery-image-file").addEventListener("change", async (event) => {
        const file = event.target.files[0];
        if (!file) return;
        await uploadImageInto(file, row.querySelector(".gallery-image-url"), row.querySelector(".gallery-image-message"));
        event.target.value = "";
      });
    }

    galleryList.querySelectorAll(".gallery-image-row").forEach(bindGalleryRow);
    addGalleryButton.addEventListener("click", () => {
      if (galleryList.querySelectorAll(".gallery-image-row").length >= 12) {
        notify("The gallery can have up to 12 images.", "error");
        return;
      }
      const row = document.createElement("div");
      row.className = "gallery-image-row";
      row.innerHTML = '<label>Image URL<input class="gallery-image-url" type="text" maxlength="1000" placeholder="https://..." required></label><label class="image-upload-label">Upload image<input class="gallery-image-file" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"></label><button class="small-action remove-gallery-image" type="button">Remove</button><span class="form-message gallery-image-message" role="status"></span>';
      galleryList.append(row);
      bindGalleryRow(row);
      row.querySelector(".gallery-image-url").focus();
    });

    heroImageFile.addEventListener("change", async () => {
      const file = heroImageFile.files[0];
      if (!file) return;
      heroImageMessage.textContent = "Uploading and applying hero image…";
      heroImageMessage.className = "form-message";
      try {
        const upload = new FormData();
        upload.append("image", file);
        const result = await request("/admin/api/hero-image", {
          method: "POST",
          body: upload,
        });
        heroImageUrl.value = result.image_url;
        heroImageMessage.textContent = "Hero image saved. Refresh the customer website to view it.";
        heroImageMessage.className = "form-message message-success";
      } catch (error) {
        heroImageMessage.textContent = error.message;
        heroImageMessage.className = "form-message message-error";
      }
      heroImageFile.value = "";
    });

    function updateLogoPreview(value) {
      if (!value) {
        logoPreviewWrap.hidden = true;
        logoPreview.hidden = true;
        logoPreview.removeAttribute("src");
        return;
      }
      try {
        const imageUrl = new URL(value, window.location.origin);
        if (imageUrl.protocol !== "https:" && imageUrl.origin !== window.location.origin) {
          throw new Error("Unsupported image URL");
        }
        logoPreview.src = imageUrl.href;
        logoPreviewWrap.hidden = false;
        logoPreview.hidden = false;
        logoPreview.onerror = () => { logoPreviewWrap.hidden = true; };
      } catch {
        logoPreviewWrap.hidden = true;
      }
    }

    logoUrl.addEventListener("input", () => updateLogoPreview(logoUrl.value.trim()));
    logoFile.addEventListener("change", async () => {
      const file = logoFile.files[0];
      if (!file) return;
      const upload = new FormData();
      upload.append("logo", file);
      logoUploadMessage.textContent = "Uploading logo…";
      logoUploadMessage.className = "form-message";
      try {
        const result = await request("/admin/api/site-logo", {
          method: "POST",
          body: upload,
        });
        logoUrl.value = result.logo_url;
        updateLogoPreview(result.logo_url);
        logoUploadMessage.textContent = "Logo uploaded and applied.";
        logoUploadMessage.className = "form-message message-success";
        notify("Website logo updated.");
      } catch (error) {
        logoUploadMessage.textContent = error.message;
        logoUploadMessage.className = "form-message message-error";
      } finally {
        logoFile.value = "";
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = document.querySelector("#settings-message");
      const button = form.querySelector('[type="submit"]');
      button.disabled = true;
      message.textContent = "";
      try {
        const settings = Object.fromEntries(new FormData(form));
        settings.workshop_gallery = Array.from(
          galleryList.querySelectorAll(".gallery-image-url"),
          (input) => input.value.trim(),
        );
        await request("/admin/api/settings", { method: "POST", body: JSON.stringify(settings) });
        notify("Website details updated.");
        message.textContent = "Your customer website has been updated.";
        message.className = "form-message message-success";
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      } finally {
        button.disabled = false;
      }
    });

    const accountForm = document.querySelector("#account-form");
    accountForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = document.querySelector("#account-message");
      const button = accountForm.querySelector('[type="submit"]');
      button.disabled = true;
      message.textContent = "";
      try {
        await request("/admin/api/account", {
          method: "POST",
          body: JSON.stringify(Object.fromEntries(new FormData(accountForm))),
        });
        window.location.reload();
      } catch (error) {
        message.textContent = error.message;
        message.className = "form-message message-error";
      } finally {
        button.disabled = false;
      }
    });
  }

  if (section === "reports") {
    document.querySelector("#print-report").addEventListener("click", () => window.print());
    const dataNode = document.querySelector("#report-data");
    if (dataNode && window.Chart) {
      const data = JSON.parse(dataNode.textContent);
      const charts = [
        { selector: "#daily-chart", values: data.daily_values, labels: data.daily_labels, label: "Booking value (₹)", color: "rgba(86,124,132,.10)" },
        { selector: "#service-chart", values: data.service_values, labels: data.service_labels, label: "Booking value (₹)", color: "#a8bdc0" },
        { selector: "#category-chart", values: data.category_values, labels: data.category_labels, label: "Expenses (₹)", color: "#c49a73" },
      ];
      charts.forEach(({ selector, values, labels, label, color }) => {
        const canvas = document.querySelector(selector);
        if (!values.length) {
          canvas.hidden = true;
          canvas.parentElement.nextElementSibling.hidden = false;
          return;
        }
        new Chart(canvas, {
          type: selector === "#daily-chart" ? "line" : "bar",
          data: {
            labels,
            datasets: [{
              label,
              data: values,
              borderColor: "#567c84",
              backgroundColor: selector === "#daily-chart" ? color : color,
              borderWidth: 2,
              borderRadius: 3,
              fill: selector === "#daily-chart",
              tension: 0.3,
              pointRadius: 3,
              pointHoverRadius: 5,
            }],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false }, tooltip: { callbacks: { label: (ctx) => ` ₹${Number(ctx.raw).toLocaleString("en-IN")}` } } },
            scales: {
              y: { beginAtZero: true, grid: { color: "#edf0ef" }, ticks: { color: "#717b7b", callback: (v) => `₹${v}` } },
              x: { grid: { display: false }, ticks: { color: "#717b7b", maxTicksLimit: 9 } },
            },
          },
        });
      });
    } else if (dataNode) {
      document.querySelectorAll(".chart-panel").forEach((panel) => {
        panel.querySelector("canvas").hidden = true;
        const message = panel.querySelector(".chart-empty");
        message.textContent = "Charts could not load. Refresh the page to try again.";
        message.hidden = false;
      });
    }
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
  }
  function formatDate(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
  }
})();
