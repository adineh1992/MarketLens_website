// MarketLens page: send the question to our API, show the answer.

const form = document.getElementById("ask-form");
const input = document.getElementById("question");
const button = document.getElementById("ask-button");
const answerBox = document.getElementById("answer");
const sourcesBox = document.getElementById("sources");

form.addEventListener("submit", async (event) => {
  event.preventDefault(); // stop the browser from reloading the page
  const question = input.value.trim();
  if (!question) return;

  // 1) Show that we are working
  button.disabled = true;
  answerBox.textContent = "Thinking... (this can take up to a minute)";
  answerBox.className = "answer waiting";
  sourcesBox.innerHTML = "";

  try {
    // 2) The request: POST /ask with JSON
    const response = await fetch("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question }),
    });
    const data = await response.json();

    // 3) The response: a number, then the data
    if (!response.ok) {
      answerBox.textContent = `Error ${response.status}: ${data.detail}`;
      answerBox.className = "answer error";
      return;
    }
    answerBox.textContent = data.answer;
    answerBox.className = "answer";
    showSources(data.sources);
  } catch (error) {
    // No number at all = the server is not running
    answerBox.textContent = "Cannot reach the server. Is uvicorn running?";
    answerBox.className = "answer error";
  } finally {
    button.disabled = false;
  }
});

function showSources(sources) {
  // The same section can come back more than once, so show each one only once
  const names = [...new Set(sources.map((s) => `${s.ticker} FY${s.fiscal_year} ${s.section}`))];
  for (const name of names) {
    const tag = document.createElement("span");
    tag.className = "source";
    tag.textContent = name;
    sourcesBox.appendChild(tag);
  }
}