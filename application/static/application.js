(() => {
  document.querySelectorAll(".profile-follow-action, .item-follow-form").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector("button.follow-button");
      if (!button || button.disabled) return;

      const previousScroll = window.scrollY;
      button.disabled = true;

      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Follow request failed");

        const data = await response.json();
        button.classList.toggle("is-following", data.is_following);
        button.innerHTML = data.is_following
          ? '<span aria-hidden="true">✓</span> Following'
          : '<span aria-hidden="true">+</span> Follow';

        const followerCount = form.closest(".profile-copy")
          ?.querySelector(".seller-follower-count");
        if (followerCount) {
          const label = data.follower_count === 1 ? "follower" : "followers";
          followerCount.textContent = `${data.follower_count} ${label}`;
        }
      } finally {
        button.disabled = false;
        window.scrollTo({ top: previousScroll, behavior: "instant" });
      }
    });
  });

  document.querySelectorAll("[data-item-carousel]").forEach((carousel) => {
    const slides = Array.from(carousel.querySelectorAll("[data-gallery-slide]"));
    const indicators = Array.from(
      carousel.querySelectorAll("[data-gallery-indicator]"),
    );
    if (slides.length < 2) return;

    let activeIndex = 0;
    const showSlide = (index) => {
      activeIndex = (index + slides.length) % slides.length;
      slides.forEach((slide, slideIndex) => {
        slide.hidden = slideIndex !== activeIndex;
        slide.classList.toggle("is-active", slideIndex === activeIndex);
      });
      indicators.forEach((indicator, indicatorIndex) => {
        const active = indicatorIndex === activeIndex;
        indicator.classList.toggle("is-active", active);
        indicator.setAttribute("aria-pressed", String(active));
      });
    };

    carousel
      .querySelector("[data-gallery-previous]")
      .addEventListener("click", () => showSlide(activeIndex - 1));
    carousel
      .querySelector("[data-gallery-next]")
      .addEventListener("click", () => showSlide(activeIndex + 1));
    indicators.forEach((indicator) => {
      indicator.addEventListener("click", () => {
        showSlide(Number(indicator.dataset.galleryIndicator));
      });
    });
  });

  document.querySelectorAll("[data-infinite-carousel]").forEach((carousel) => {
    const track = carousel.querySelector("[data-carousel-track]");
    const group = track && track.querySelector("[data-carousel-group]");
    if (!group || group.children.length < 2) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    while (group.scrollWidth < carousel.clientWidth * 1.25) {
      Array.from(group.children).forEach((card) => {
        const duplicateCard = card.cloneNode(true);
        duplicateCard.setAttribute("aria-hidden", "true");
        duplicateCard.inert = true;
        group.append(duplicateCard);
      });
    }

    const duplicate = group.cloneNode(true);
    duplicate.setAttribute("aria-hidden", "true");
    duplicate.inert = true;
    track.append(duplicate);
    carousel.classList.add("is-looping");
  });

  document.querySelectorAll("[data-listing-border-color]").forEach((input) => {
    const preview = input
      .closest(".listing-border-color-field")
      ?.querySelector("[data-listing-border-preview]");
    if (!preview) return;
    const updatePreview = () => {
      preview.style.setProperty("--listing-border-color", input.value);
    };
    input.addEventListener("input", updatePreview);
    input.addEventListener("change", updatePreview);
    updatePreview();
  });

  document.querySelectorAll(".site-theme-picker").forEach((picker) => {
    const valueInput = picker.querySelector("[data-theme-value]");
    const trigger = picker.querySelector("[data-theme-trigger]");
    const currentLabel = picker.querySelector("[data-theme-current-label]");
    const optionsList = picker.querySelector("[data-theme-options]");
    const options = Array.from(picker.querySelectorAll("[data-theme-option]"));
    const preview = picker.querySelector("[data-theme-home-preview]");
    const previewName = preview?.querySelector("[data-theme-preview-name]");
    if (
      !valueInput ||
      !trigger ||
      !currentLabel ||
      !optionsList ||
      !options.length ||
      !preview ||
      !previewName
    ) return;

    const selectedOption = () =>
      options.find((option) => option.dataset.themeOption === valueInput.value) ||
      options[0];
    const closeOptions = () => {
      optionsList.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
    };
    const hidePreview = () => {
      preview.hidden = true;
    };
    const showPreview = (option) => {
      preview.dataset.siteTheme = option.dataset.themeOption;
      previewName.textContent =
        `${option.querySelector("span").textContent.trim()} homepage preview`;
      preview.hidden = false;
    };
    const selectOption = (option) => {
      valueInput.value = option.dataset.themeOption;
      currentLabel.textContent = option.querySelector("span").textContent.trim();
      options.forEach((candidate) => {
        candidate.setAttribute(
          "aria-selected",
          String(candidate === option),
        );
      });
      closeOptions();
      hidePreview();
      trigger.focus();
    };
    const focusOptionAt = (index) => {
      const boundedIndex = (index + options.length) % options.length;
      options[boundedIndex].focus();
    };
    const openOptions = (focusSelected = false) => {
      optionsList.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
      if (focusSelected) selectedOption().focus();
    };

    trigger.addEventListener("click", () => {
      if (optionsList.hidden) openOptions(true);
      else closeOptions();
    });
    trigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openOptions(true);
      }
    });

    options.forEach((option, index) => {
      option.addEventListener("pointerenter", () => showPreview(option));
      option.addEventListener("focus", () => showPreview(option));
      option.addEventListener("click", () => selectOption(option));
      option.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          focusOptionAt(index + 1);
        } else if (event.key === "ArrowUp") {
          event.preventDefault();
          focusOptionAt(index - 1);
        } else if (event.key === "Home") {
          event.preventDefault();
          options[0].focus();
        } else if (event.key === "End") {
          event.preventDefault();
          options[options.length - 1].focus();
        } else if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectOption(option);
        } else if (event.key === "Escape") {
          event.preventDefault();
          closeOptions();
          hidePreview();
          trigger.focus();
        }
      });
    });
    optionsList.addEventListener("pointerleave", hidePreview);
    picker.addEventListener("focusout", (event) => {
      if (!picker.contains(event.relatedTarget)) {
        closeOptions();
        hidePreview();
      }
    });
    document.addEventListener("pointerdown", (event) => {
      if (!picker.contains(event.target)) {
        closeOptions();
        hidePreview();
      }
    });
  });

  document.querySelectorAll("[data-variants-editor]").forEach((editor) => {
    const form = editor.closest("form");
    const valueInput = editor.querySelector("[data-variants-json]");
    const rows = editor.querySelector("[data-variant-rows]");
    const addButton = editor.querySelector("[data-add-variant]");
    const stockField = form?.querySelector(".listing-base-stock-field");
    if (!form || !valueInput || !rows || !addButton) return;

    const initialVariants = JSON.parse(valueInput.value || "[]");
    const addInput = (row, label, name, value, type, attributes = {}) => {
      const wrapper = document.createElement("label");
      wrapper.className = "listing-variant-input";
      const caption = document.createElement("span");
      caption.textContent = label;
      const input = document.createElement("input");
      input.type = type;
      input.dataset.variantField = name;
      input.value = value ?? "";
      Object.entries(attributes).forEach(([key, attributeValue]) => {
        input.setAttribute(key, attributeValue);
      });
      input.addEventListener("input", syncHiddenValue);
      wrapper.append(caption, input);
      row.append(wrapper);
    };

    const createRow = (variant = {}) => {
      const row = document.createElement("div");
      row.className = "listing-variant-row";
      if (variant.id) row.dataset.variantId = variant.id;
      addInput(row, "Choice name", "name", variant.name, "text", {
        maxlength: "100",
        required: "",
        placeholder: "e.g. Blue glaze",
      });
      addInput(row, "Price (optional)", "price", variant.price, "number", {
        min: "0.01",
        step: "0.01",
        placeholder: "Uses listing price",
      });
      addInput(row, "Available stock", "stock", variant.stock, "number", {
        min: "0",
        step: "1",
        required: "",
        placeholder: "Quantity",
      });
      const removeButton = document.createElement("button");
      removeButton.type = "button";
      removeButton.className = "text-link destructive-link listing-variant-remove";
      removeButton.textContent = "Remove";
      removeButton.addEventListener("click", () => {
        row.remove();
        syncHiddenValue();
        syncBaseStockVisibility();
      });
      row.append(removeButton);
      rows.append(row);
      syncBaseStockVisibility();
    };

    function syncHiddenValue() {
      const variants = Array.from(rows.querySelectorAll(".listing-variant-row")).map(
        (row) => {
          const variant = {
            name: row.querySelector('[data-variant-field="name"]').value,
            price: row.querySelector('[data-variant-field="price"]').value,
            stock: row.querySelector('[data-variant-field="stock"]').value,
          };
          if (row.dataset.variantId) variant.id = row.dataset.variantId;
          return variant;
        },
      );
      valueInput.value = JSON.stringify(variants);
    }

    function syncBaseStockVisibility() {
      if (stockField) {
        stockField.hidden = rows.querySelectorAll(".listing-variant-row").length > 0;
      }
    }

    initialVariants.forEach((variant) => createRow(variant));
    addButton.addEventListener("click", () => createRow());
    form.addEventListener("submit", syncHiddenValue);
    syncBaseStockVisibility();
  });

  document.querySelectorAll("[data-variant-select]").forEach((select) => {
    const form = select.closest("form");
    const quantity = form?.querySelector('input[name="quantity"]');
    const price = form?.closest(".item-information")?.querySelector("[data-item-price]");
    const stock = form?.closest(".item-information")?.querySelector("[data-item-stock]");
    const submit = form?.querySelector('button[type="submit"]');
    if (!quantity || !price || !stock || !submit) return;

    const updateSelection = () => {
      const option = select.selectedOptions[0];
      if (!option?.value) {
        price.textContent = "Select an option to see its price";
        stock.textContent = "Choose an option to check availability.";
        quantity.max = "0";
        quantity.value = "1";
        submit.disabled = true;
        return;
      }

      const available = Number(option.dataset.stock);
      price.textContent = `$${option.dataset.price}`;
      stock.textContent = available
        ? `${available} available`
        : "This option is out of stock.";
      quantity.max = String(available);
      if (available && Number(quantity.value) > available) {
        quantity.value = String(available);
      }
      if (!available) quantity.value = "1";
      submit.disabled = available === 0;
    };

    select.addEventListener("change", updateSelection);
    updateSelection();
  });

  document.querySelectorAll(".listing-images-field").forEach((field) => {
    const input = field.querySelector('input[type="file"]');
    const list = field.querySelector("[data-selected-image-list]");
    const message = field.querySelector("[data-image-upload-message]");
    if (!input || !list || !message) return;

    const maxFiles = Number(input.dataset.maxFiles);
    const selectedFiles = [];
    const browseButton = field.querySelector("[data-browse-images]");
    field.classList.add("has-enhanced-upload");
    input.classList.add("file-input-enhanced");
    input.tabIndex = -1;
    browseButton.hidden = false;
    input.disabled = maxFiles === 0;
    browseButton.disabled = maxFiles === 0;
    browseButton.addEventListener("click", () => input.click());

    const syncInputFiles = () => {
      const transfer = new DataTransfer();
      selectedFiles.forEach((file) => transfer.items.add(file));
      input.files = transfer.files;
    };

    const renderSelectedFiles = () => {
      list.replaceChildren();
      list.hidden = selectedFiles.length === 0;
      selectedFiles.forEach((file, index) => {
        const row = document.createElement("div");
        row.className = "selected-image-entry";
        const name = document.createElement("span");
        name.textContent = file.name;
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Remove";
        remove.setAttribute("aria-label", `Remove ${file.name}`);
        remove.className = "selected-image-remove";
        remove.addEventListener("click", () => {
          selectedFiles.splice(index, 1);
          syncInputFiles();
          renderSelectedFiles();
        });
        row.append(name, remove);
        list.append(row);
      });
      message.textContent =
        `${selectedFiles.length} of ${maxFiles} new photo` +
        `${maxFiles === 1 ? "" : "s"} selected.`;
      syncInputFiles();
    };

    input.addEventListener("change", () => {
      const incomingFiles = Array.from(input.files);
      let rejectedCount = 0;
      incomingFiles.forEach((file) => {
        if (selectedFiles.length < maxFiles) {
          selectedFiles.push(file);
        } else {
          rejectedCount += 1;
        }
      });
      renderSelectedFiles();
      if (rejectedCount) {
        message.textContent +=
          ` Only ${maxFiles} additional photo${maxFiles === 1 ? "" : "s"} can be added; remove a selected photo to choose another.`;
      }
    });

    renderSelectedFiles();
  });
})();
