const form = document.getElementById("uploadForm");
const imageInput = document.getElementById("imageInput");
const submitButton = document.getElementById("submitButton");
const result = document.getElementById("result");

const MAX_FILE_BYTES = 5 * 1024 * 1024;

imageInput.addEventListener("change", () => {
  result.textContent = "";
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  const file = imageInput.files[0];

  if (!file) {
    result.textContent = "Please choose an image.";
    return;
  }

  if (file.size >= MAX_FILE_BYTES) {
    result.textContent = "Please choose an image smaller than 5 MiB.";
    return;
  }

  const formData = new FormData();
  formData.append("image", file);

  submitButton.disabled = true;
  result.textContent = "Classifying image...";

  try {
    const response = await fetch("/predict", {
      method: "POST",
      body: formData,
    });

    const data = await response.json().catch(() => ({}));

    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status}).`);
    }

    if (typeof data.label !== "string" || !Number.isFinite(data.confidence)) {
      throw new Error("The server returned an unexpected response.");
    }

    const score = (data.confidence * 100).toFixed(1);
    result.textContent = `Prediction: ${data.label} (${score}% model score)`;
  } catch (error) {
    result.textContent = error.message || "Could not reach the server.";
  } finally {
    submitButton.disabled = false;
  }
});