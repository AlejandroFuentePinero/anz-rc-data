// Player search: finds a Player by Display Name or Melee username and links each one found to `href(player)`; `only`
// narrows it to some Players (the Leaderboard's lookup, to those ranked in its view).
const playersReady = fetch("data/players.json").then((response) => response.json());

function playerSearch(input, results, href, only = () => true) {
  playersReady.then((players) => {
    input.addEventListener("input", () => {
      const query = input.value.trim().toLowerCase();
      results.replaceChildren();
      if (!query) return;
      // An exact name first, then a name that starts with the query, then any that contains it, so a short
      // username like "na" is not crowded out of the 20 by names that only contain it.
      const closeness = (player) =>
        Math.min(...[player.name, ...player.usernames].map((name) => {
          name = name.toLowerCase();
          return name === query ? 0 : name.startsWith(query) ? 1 : name.includes(query) ? 2 : 3;
        }));
      const found = players
        .map((player) => [closeness(player), player])
        .filter(([rank, player]) => rank < 3 && only(player))
        .sort(([a, x], [b, y]) => a - b || x.name.localeCompare(y.name))
        .map(([, player]) => player)
        .slice(0, 20);
      for (const player of found) {
        const item = document.createElement("li");
        const link = document.createElement("a");
        link.href = href(player);
        link.textContent = player.name;
        item.append(link);
        if (player.usernames.some((username) => username !== player.name)) {
          item.append(` (${player.usernames.join(", ")})`);
        }
        results.append(item);
      }
    });
    // The keys: Down and Up move through the results, Enter opens the one marked, else the first.
    input.addEventListener("keydown", (event) => {
      const items = [...results.children];
      if (!items.length || !["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) return;
      event.preventDefault();
      const marked = items.findIndex((item) => item.classList.contains("marked"));
      if (event.key === "Enter") {
        items[Math.max(marked, 0)].querySelector("a").click();
        return;
      }
      const next = (marked + (event.key === "ArrowDown" ? 1 : -1) + items.length + (marked < 0 && event.key === "ArrowUp" ? 1 : 0)) % items.length;
      items.forEach((item, n) => item.classList.toggle("marked", n === next));
      items[next].scrollIntoView({ block: "nearest" });
    });
  });
}

// The site search opens the Player's card.
playerSearch(document.getElementById("search"), document.getElementById("search-results"), (player) => `player.html#${player.slug}`);

// Its results open over the page, so they close once used or left: on Escape, on a click elsewhere, and when the
// page moves to another card.
const siteResults = document.getElementById("search-results");
window.addEventListener("hashchange", () => {
  siteResults.replaceChildren();
  document.getElementById("search").value = "";
});
document.addEventListener("click", (event) => { if (!event.target.closest("header .search")) siteResults.replaceChildren(); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape") siteResults.replaceChildren(); });
