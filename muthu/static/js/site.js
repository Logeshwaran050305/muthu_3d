(() => {
  const backgroundVideo = document.querySelector(".scroll-background-video");
  if (backgroundVideo) {
    let scrollFrame = null;
    const seekToScrollPosition = () => {
      scrollFrame = null;
      if (backgroundVideo.readyState < HTMLMediaElement.HAVE_METADATA || !Number.isFinite(backgroundVideo.duration)) return;
      const scrollableHeight = document.documentElement.scrollHeight - window.innerHeight;
      const scrollProgress = scrollableHeight > 0
        ? Math.min(1, Math.max(0, window.scrollY / scrollableHeight))
        : 0;
      const targetTime = scrollProgress * Math.max(0, backgroundVideo.duration - 0.05);
      if (Math.abs(backgroundVideo.currentTime - targetTime) > 1 / 30) {
        backgroundVideo.currentTime = targetTime;
      }
    };
    const queueVideoSeek = () => {
      if (scrollFrame === null) {
        scrollFrame = window.requestAnimationFrame(seekToScrollPosition);
      }
    };
    backgroundVideo.addEventListener("loadedmetadata", queueVideoSeek);
    backgroundVideo.addEventListener("loadeddata", queueVideoSeek);
    window.addEventListener("scroll", queueVideoSeek, { passive: true });
    window.addEventListener("resize", queueVideoSeek);
    queueVideoSeek();
  }

  const galleryTrack = document.querySelector(".workshop-gallery-track");
  if (galleryTrack) {
    const pages = Array.from(galleryTrack.querySelectorAll(".book-page"));
    const galleryButtons = document.querySelectorAll(".workshop-gallery-button");
    const countLabel = document.getElementById("workshop-gallery-count");
    let currentIndex = 0;
    let isFlipping = false;

    const updateBookUi = () => {
      if (countLabel) {
        countLabel.textContent = `${currentIndex + 1} / ${pages.length}`;
      }
      galleryButtons.forEach((button) => {
        const direction = Number(button.dataset.galleryDirection);
        button.disabled = direction < 0 ? currentIndex <= 0 : currentIndex >= pages.length - 1;
      });
    };

    const flipTo = (targetIndex) => {
      if (isFlipping || targetIndex === currentIndex || targetIndex < 0 || targetIndex >= pages.length) {
        return;
      }
      isFlipping = true;
      const goingNext = targetIndex > currentIndex;
      const outgoing = pages[currentIndex];
      const incoming = pages[targetIndex];
      const flipClass = goingNext ? "is-flipping-out-next" : "is-flipping-out-prev";

      incoming.classList.add("is-under");
      outgoing.classList.remove("is-active");
      outgoing.classList.add(flipClass);

      currentIndex = targetIndex;
      updateBookUi();

      window.setTimeout(() => {
        outgoing.classList.remove(flipClass);
        incoming.classList.remove("is-under");
        incoming.classList.add("is-active");
        isFlipping = false;
      }, 620);
    };

    galleryButtons.forEach((button) => {
      button.addEventListener("click", () => {
        flipTo(currentIndex + Number(button.dataset.galleryDirection));
      });
    });

    galleryTrack.addEventListener("keydown", (event) => {
      if (event.key === "ArrowRight") {
        event.preventDefault();
        flipTo(currentIndex + 1);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        flipTo(currentIndex - 1);
      }
    });

    let startX = null;
    let startY = null;
    const onPointerStart = (x, y) => {
      startX = x;
      startY = y;
    };
    const onPointerEnd = (x, y) => {
      if (startX === null || startY === null) return;
      const dx = x - startX;
      const dy = y - startY;
      startX = null;
      startY = null;
      if (Math.abs(dx) > 35 && Math.abs(dx) > Math.abs(dy)) {
        flipTo(currentIndex + (dx < 0 ? 1 : -1));
      } else if (Math.abs(dx) < 8 && Math.abs(dy) < 8) {
        const rect = galleryTrack.getBoundingClientRect();
        const clickedRightHalf = x - rect.left >= rect.width / 2;
        flipTo(currentIndex + (clickedRightHalf ? 1 : -1));
      }
    };

    galleryTrack.addEventListener("touchstart", (event) => {
      if (event.touches.length === 1) {
        onPointerStart(event.touches[0].clientX, event.touches[0].clientY);
      }
    }, { passive: true });
    galleryTrack.addEventListener("touchend", (event) => {
      if (event.changedTouches.length === 1) {
        onPointerEnd(event.changedTouches[0].clientX, event.changedTouches[0].clientY);
      }
    }, { passive: true });

    galleryTrack.addEventListener("mousedown", (event) => {
      onPointerStart(event.clientX, event.clientY);
    });
    galleryTrack.addEventListener("mouseup", (event) => {
      onPointerEnd(event.clientX, event.clientY);
    });
    galleryTrack.addEventListener("mouseleave", () => {
      startX = null;
      startY = null;
    });

    updateBookUi();
  }

  const menuButton = document.querySelector(".menu-toggle");
  const nav = document.querySelector(".primary-nav");
  if (menuButton && nav) {
    menuButton.addEventListener("click", () => {
      const open = menuButton.getAttribute("aria-expanded") !== "true";
      menuButton.setAttribute("aria-expanded", String(open));
      menuButton.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
      nav.classList.toggle("nav-open", open);
    });
    nav.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        menuButton.setAttribute("aria-expanded", "false");
        nav.classList.remove("nav-open");
      });
    });
  }

  const mobileLanguage = document.querySelector("#mobile-language");
  if (mobileLanguage) {
    mobileLanguage.addEventListener("change", () => {
      const url = new URL(window.location.href);
      url.searchParams.set("lang", mobileLanguage.value);
      url.hash = "";
      window.location.assign(url);
    });
  }

  const dateInput = document.querySelector("#date");
  if (dateInput) {
    const now = new Date();
    const localDate = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
    dateInput.min = localDate.toISOString().slice(0, 10);
  }

  const serviceSelect = document.querySelector("#service");
  const bookingServiceImage = document.querySelector("#booking-service-image");
  if (serviceSelect && bookingServiceImage) {
    const updateBookingImage = () => {
      const option = serviceSelect.selectedOptions[0];
      if (!option.dataset.imageUrl) return;
      bookingServiceImage.src = option.dataset.imageUrl;
      bookingServiceImage.alt = option.dataset.imageAlt || "Selected service photo";
    };
    serviceSelect.addEventListener("change", updateBookingImage);
    updateBookingImage();
  }

  const trackingForm = document.querySelector("#tracking-form");
  if (trackingForm) {
    const results = document.querySelector("#tracking-results");
    const message = document.querySelector("#tracking-message");
    trackingForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      message.textContent = "";
      message.className = "form-message";
      const button = trackingForm.querySelector('button[type="submit"]');
      button.disabled = true;
      button.innerHTML = "<span>Checking bookings…</span>";
      results.setAttribute("aria-busy", "true");
      try {
        const response = await fetch("/api/bookings/track", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ phone: trackingForm.elements.phone.value.trim() }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "We couldn't check your bookings. Please try again.");
        results.replaceChildren();
        if (!result.bookings.length) {
          const empty = document.createElement("div");
          empty.className = "tracking-empty";
          const title = document.createElement("strong");
          title.textContent = "No bookings found";
          const description = document.createElement("p");
          description.textContent = "We couldn't find a booking for that number. Check the number and try again, or call the workshop.";
          empty.append(title, description);
          results.append(empty);
          return;
        }
        result.bookings.forEach((booking) => {
          const article = document.createElement("article");
          article.className = "booking-result";
          const header = document.createElement("div");
          header.className = "booking-result-header";
          const reference = document.createElement("strong");
          reference.className = "booking-result-reference";
          reference.textContent = booking.booking_id;
          const status = document.createElement("span");
          status.className = `status status-${booking.status}`;
          status.textContent = booking.status;
          header.append(reference, status);
          const service = document.createElement("h3");
          service.textContent = booking.service;
          const appointment = document.createElement("p");
          appointment.className = "booking-result-appointment";
          appointment.textContent = `${formatBookingDate(booking.date)} · ${booking.time}`;
          const price = document.createElement("div");
          price.className = "booking-result-price";
          const priceLabel = document.createElement("span");
          priceLabel.textContent = "Order price";
          const priceValue = document.createElement("strong");
          priceValue.textContent = booking.amount === null
            ? "Price to be confirmed"
            : `₹${Number(booking.amount).toLocaleString("en-IN", {
              minimumFractionDigits: 2,
              maximumFractionDigits: 2,
            })}`;
          price.append(priceLabel, priceValue);
          article.append(header, service, appointment, price);
          results.append(article);
        });
      } catch (error) {
        message.textContent = error.message || "We couldn't reach the workshop. Please try again.";
        message.classList.add("message-error");
      } finally {
        results.removeAttribute("aria-busy");
        button.disabled = false;
        button.innerHTML = "<span>Find my bookings</span><span aria-hidden=\"true\">↗</span>";
      }
    });
  }

  const form = document.querySelector("#booking-form");
  if (!form) return;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    document.querySelectorAll(".field-error").forEach((node) => {
      node.textContent = "";
      node.previousElementSibling?.classList.remove("input-error");
    });
    const message = document.querySelector("#form-message");
    message.textContent = "";
    message.className = "form-message";
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    button.innerHTML = "<span>Sending request…</span>";

    const payload = Object.fromEntries(new FormData(form));
    try {
      const response = await fetch("/api/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = await response.json();
      if (!response.ok) {
        if (result.errors) {
          Object.entries(result.errors).forEach(([name, text]) => {
            const error = document.querySelector(`[data-error="${name}"]`);
            const input = form.elements.namedItem(name);
            if (error) error.textContent = text;
            if (input) input.classList.add("input-error");
          });
          message.textContent = "Please check the highlighted fields.";
        } else {
          message.textContent = result.error || "We couldn't send your request. Please try again.";
        }
        message.classList.add("message-error");
        return;
      }
      document.querySelector("#success-reference").textContent = result.booking_id;
      form.hidden = true;
      document.querySelector(".form-step").hidden = true;
      document.querySelector("#booking-success").hidden = false;
    } catch {
      message.textContent = "We couldn't reach the workshop. Check your connection and try again.";
      message.classList.add("message-error");
    } finally {
      button.disabled = false;
      button.innerHTML = "<span>Request booking</span><span aria-hidden=\"true\">↗</span>";
    }
  });

  function formatBookingDate(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString("en-IN", {
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
  }
})();
