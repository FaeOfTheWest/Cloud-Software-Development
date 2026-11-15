const LOCAL_HOSTS = ["localhost", "127.0.0.1", ""];
const API_URL = LOCAL_HOSTS.includes(location.hostname)
  ? "http://localhost:5000"
  : "";

// ---------------------------------------------------------------- helpers

// Build DOM nodes with textContent so API data is never parsed as HTML.
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function dataItem(title, lines) {
  const item = el("div", undefined, "data-item");
  item.append(el("strong", title));
  lines.forEach((line) => item.append(el("p", line)));
  return item;
}

function bookItem(b, { showStatus = false, showDates = false } = {}) {
  const item = dataItem(b.bookTitle, [`Author: ${b.author}`, `ID: ${b.id}`]);

  if (showStatus) {
    const p = el("p", "Status: ");
    const borrowed = b.currentHolder !== null;
    p.append(
      el(
        "span",
        borrowed ? `Borrowed (User ${b.currentHolder})` : "Available",
        borrowed ? "status borrowed" : "status available"
      )
    );
    item.append(p);
  }
  if (showDates) {
    if (b.borrowDate) item.append(el("p", `Borrowed: ${b.borrowDate}`));
    if (b.dueDate) item.append(el("p", `Due: ${b.dueDate}`));
  }
  return item;
}

async function api(path, options) {
  const response = await fetch(`${API_URL}${path}`, options);
  if (response.status === 401) {
    setLoggedIn(false);
    return { success: false, message: "Please log in" };
  }
  try {
    return await response.json();
  } catch {
    return { success: false, message: `Server error (${response.status})` };
  }
}

function setLoggedIn(loggedIn, name) {
  document.getElementById("app").hidden = !loggedIn;
  document.getElementById("loggedOutMsg").hidden = loggedIn;
  document.getElementById("loginLink").hidden = loggedIn;
  document.getElementById("logoutLink").hidden = !loggedIn;
  const greeting = document.getElementById("greeting");
  greeting.hidden = !loggedIn;
  greeting.textContent = loggedIn ? `Hello, ${name}` : "";
}

function readText(id, label, maxLen) {
  const v = document.getElementById(id).value.trim();
  if (!v) throw new Error(`${label} is required`);
  if (v.length > maxLen) {
    throw new Error(`${label} must be at most ${maxLen} characters`);
  }
  return v;
}

function readId(id, label) {
  const raw = document.getElementById(id).value.trim();
  const n = Number(raw);
  if (!raw || !Number.isInteger(n) || n < 1 || n > 2147483647) {
    throw new Error(`${label} must be a positive whole number`);
  }
  return n;
}

// Shared submit handler: getBody() may throw an Error with a user message.
function bindForm(formId, msgId, path, getBody, onSuccess) {
  const form = document.getElementById(formId);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const result = await api(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getBody()),
      });
      showMessage(msgId, result.message || "Done", result.success);
      if (result.success) {
        form.reset();
        onSuccess();
      }
    } catch (err) {
      showMessage(msgId, err.message || "Request failed", false);
    }
  });
}

// ------------------------------------------------------------------ loaders

async function loadList(listId, path, emptyText, failText, render) {
  const list = document.getElementById(listId);
  try {
    const result = await api(path);
    if (!result.success) throw new Error(result.message);

    list.replaceChildren();
    if (result.data.length === 0) {
      list.append(el("p", emptyText, "empty"));
      return;
    }
    result.data.forEach((row) => list.append(render(row)));
  } catch (err) {
    console.error(failText, err);
    list.replaceChildren(el("p", failText, "error-text"));
  }
}

function loadUsers() {
  return loadList(
    "usersList",
    "/api/users",
    "No users found",
    "Failed to load users",
    (u) => dataItem(u.name, [`ID: ${u.id}`, `Email: ${u.email}`])
  );
}

function loadBooks() {
  return loadList(
    "booksList",
    "/api/books",
    "No books found",
    "Failed to load books",
    (b) => bookItem(b, { showStatus: true, showDates: true })
  );
}

function loadAvailableBooks() {
  return loadList(
    "availableBooksList",
    "/api/books/available",
    "No books available",
    "Failed to load available books",
    (b) => bookItem(b, { showStatus: true })
  );
}

function refreshBooks() {
  loadBooks();
  loadAvailableBooks();
}

// -------------------------------------------------------------------- forms

bindForm(
  "userForm",
  "userFormMsg",
  "/api/users",
  () => ({
    name: readText("userName", "Name", 100),
    email: readText("userEmail", "Email", 254),
  }),
  loadUsers
);

bindForm(
  "addBookForm",
  "addBookFormMsg",
  "/api/books/add",
  () => ({
    bookTitle: readText("bookTitle", "Title", 200),
    author: readText("bookAuthor", "Author", 100),
  }),
  refreshBooks
);

bindForm(
  "borrowForm",
  "borrowFormMsg",
  "/api/books/borrow",
  () => ({
    bookId: readId("borrowBookId", "Book ID"),
    userId: readId("borrowUserId", "User ID"),
    dueDate: readText("borrowDueDate", "Due date", 10),
  }),
  refreshBooks
);

bindForm(
  "returnForm",
  "returnFormMsg",
  "/api/books/return",
  () => ({ bookId: readId("returnBookId", "Book ID") }),
  refreshBooks
);

// Due date can't be in the past (local date, YYYY-MM-DD)
document.getElementById("borrowDueDate").min =
  new Date().toLocaleDateString("en-CA");

// ------------------------------------------------------------------- lookup

document.getElementById("lookupUserBtn").addEventListener("click", async () => {
  const out = document.getElementById("userBooksResult");

  let userId;
  try {
    userId = readId("userIdLookup", "User ID");
  } catch (err) {
    out.replaceChildren(el("p", err.message, "error-text"));
    return;
  }

  try {
    const result = await api(`/api/users/${userId}/books`);

    if (!result.success) {
      out.replaceChildren(el("p", result.message, "error-text"));
      return;
    }
    if (result.data.length === 0) {
      out.replaceChildren(el("p", `${result.userName} has no books`, "empty"));
      return;
    }
    out.replaceChildren(
      el("h3", `Books by ${result.userName}`, "result-title"),
      ...result.data.map((b) => bookItem(b, { showDates: true }))
    );
  } catch (err) {
    console.error("Error:", err);
    out.replaceChildren(el("p", "Error loading user books", "error-text"));
  }
});

// ------------------------------------------------------------------ startup

document.getElementById("reloadUsersBtn").addEventListener("click", loadUsers);
document.getElementById("reloadBooksBtn").addEventListener("click", loadBooks);
document
  .getElementById("reloadAvailableBtn")
  .addEventListener("click", loadAvailableBooks);

async function init() {
  document.getElementById("loginLink").href = `${API_URL}/login`;
  document.getElementById("logoutLink").href = `${API_URL}/logout`;

  const me = await api("/api/me");
  setLoggedIn(Boolean(me.authenticated), me.name);
  if (me.authenticated) {
    loadUsers();
    loadBooks();
    loadAvailableBooks();
  }
}

init();