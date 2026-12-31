/** Keyboard-first name and tag search. Selecting a match never arms drawing. */
class PresetSearch {
  constructor(getCards, onChoose) {
    this.dialog = document.getElementById("search-dialog");
    this.input = document.getElementById("search-input");
    this.list = document.getElementById("search-results");
    this.getCards = getCards;
    this.onChoose = onChoose;
    document.getElementById("btn-search-close").addEventListener("click", () => this.dialog.close());
    this.input.addEventListener("input", () => this.render());
    this.input.addEventListener("keydown", (event) => {
      if (event.isComposing || !this.matches.length) return;
      if (event.key === "Enter") {
        event.preventDefault();
        if (!event.repeat) this.choose(this.index);
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        this.highlight(this.index + (event.key === "ArrowUp" ? -1 : 1));
      }
    });
    this.list.addEventListener("click", (event) => {
      const option = event.target.closest("[role=option]");
      if (option) this.choose(Number(option.dataset.index));
    });
  }

  open() {
    this.input.value = "";
    this.dialog.showModal();
    this.input.focus();
    this.render();
  }

  choose(index) {
    this.dialog.close();
    this.onChoose(this.matches[index]);
  }

  highlight(index) {
    const previous = this.list.children[this.index];
    if (previous) previous.setAttribute("aria-selected", "false");
    this.index = (index + this.matches.length) % this.matches.length;
    const option = this.list.children[this.index];
    option.setAttribute("aria-selected", "true");
    this.input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({block: "nearest"});
  }

  render() {
    const terms = this.input.value.toLowerCase().trim().split(/\s+/);
    this.matches = this.getCards().filter((card) => {
      const text = [card.name, card.id, card.ownerTag, ...card.tags].join(" ").toLowerCase();
      return terms.every((term) => text.includes(term));
    });
    this.list.replaceChildren();
    this.input.removeAttribute("aria-activedescendant");
    this.list.scrollTop = 0;
    if (!this.matches.length) {
      this.list.innerHTML = '<p class="manage-preset-empty" role="status">没有匹配的预设，换个关键词试试。</p>';
      return;
    }
    this.matches.forEach((card, index) => {
      const option = document.createElement("div");
      option.setAttribute("role", "option");
      option.id = "match-" + index;
      option.dataset.index = index;
      option.className = "search-result";
      const title = document.createElement("strong");
      title.textContent = card.name;
      option.title = card.name;
      const owner = document.createElement("span");
      owner.textContent = card.isCustom ? "自定义" : card.ownerTag;
      option.append(title, owner);
      this.list.appendChild(option);
    });
    this.highlight(0);
  }
}

window.PresetSearch = PresetSearch;
