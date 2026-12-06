import json
import math
import warnings
from io import BytesIO
from pathlib import Path

import tensorflow as tf
from flask import Flask, jsonify, request
from PIL import Image, UnidentifiedImageError
from flask import Flask, jsonify, request, send_from_directory

# app.py is in server/, so go up to the project folder.
BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "model"

IMAGE_SIZE = (128, 128)
MAX_REQUEST_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 10_000_000
MAX_DIMENSION = 10_000
ALLOWED_FORMATS = {"JPEG", "PNG"}

app = Flask(
    __name__,
    static_folder=str(BASE_DIR / "client"),
    static_url_path="/static",
)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
app.config["MAX_FORM_PARTS"] = 10

# Load the saved model and class names once when the server starts.
model = tf.keras.models.load_model(
    MODEL_DIR / "cat_dog_model.keras",
    compile=False,
)

with (MODEL_DIR / "class_names.json").open(encoding="utf-8") as file:
    class_names = json.load(file)

if (
    not isinstance(class_names, list)
    or len(class_names) != 2
    or not all(isinstance(name, str) for name in class_names)
):
    raise ValueError("class_names.json must contain two class names.")

print("Model loaded successfully.")
print("Class names:", class_names)


@app.errorhandler(413)
def request_too_large(error):
    return jsonify(error="The request must be smaller than 5 MiB."), 413

@app.get("/")
def home():
    return send_from_directory(app.static_folder, "index.html")


@app.post("/predict")
def predict():
    if request.mimetype != "multipart/form-data":
        return jsonify(error="Send a multipart image upload."), 415

    uploaded = request.files.get("image")

    if uploaded is None or not uploaded.filename:
        return jsonify(error="Choose an image to upload."), 400

    image_bytes = uploaded.read()

    if not image_bytes:
        return jsonify(error="The uploaded file is empty."), 400

    try:
        # Inspect the image itself rather than trusting its filename.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(BytesIO(image_bytes)) as image:
                if image.format not in ALLOWED_FORMATS:
                    return jsonify(
                        error="Only JPEG and PNG images are allowed."
                    ), 400

                width, height = image.size

                if (
                    width <= 0
                    or height <= 0
                    or width > MAX_DIMENSION
                    or height > MAX_DIMENSION
                    or width * height > MAX_IMAGE_PIXELS
                ):
                    return jsonify(error="Image dimensions are too large."), 400

                if getattr(image, "n_frames", 1) != 1:
                    return jsonify(error="Animated images are not supported."), 400

                image.verify()

        # Match the preprocessing used during training.
        image_tensor = tf.io.decode_image(
            image_bytes,
            channels=3,
            expand_animations=False,
        )
        image_tensor = tf.image.resize(image_tensor, IMAGE_SIZE)
        image_tensor = tf.cast(image_tensor, tf.float32) / 255.0
        batch = tf.expand_dims(image_tensor, axis=0)

    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
        tf.errors.OpError,
    ):
        return jsonify(error="The image is invalid or could not be decoded."), 400

    try:
        probability = float(model.predict(batch, verbose=0)[0][0])

        if not math.isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError("Model returned an invalid probability.")

        # The sigmoid output is the score for the second class.
        index = 1 if probability > 0.5 else 0
        confidence = probability if index == 1 else 1 - probability

        if class_names[index] not in class_names:
            raise ValueError("Predicted class name is not in class_names.json.")
        elif class_names[index] == "dogs" and confidence > 0.75:
            return jsonify(
                label="It's a dog, for sure!",
                confidence=confidence,
            )
        elif class_names[index] == "dogs" and 0.75 > confidence >= 0.5:
            return jsonify(
                label="It's a dog.",
                confidence=confidence,
            )
        elif class_names[index] == "dogs" and confidence < 0.5:
            return jsonify(
                label="It's a dog, probably...",
                confidence=confidence,
            )
        elif class_names[index] == "cats" and confidence > 0.75:
            return jsonify(
                label="It's a cat, for sure!",
                confidence=confidence,
            )
        elif class_names[index] == "cats" and 0.75 > confidence >= 0.5:
            return jsonify(
                label="It's a cat.",
                confidence=confidence,
            )
        elif class_names[index] == "cats" and confidence < 0.5:
            return jsonify(
                label="It's a cat, probably...",
                confidence=confidence,
            )


    except Exception:
        app.logger.exception("Prediction failed")
        return jsonify(error="Prediction failed. Please try again."), 500


if __name__ == "__main__":
    # Local testing only. We will use a production server for the cloud.
    app.run(host="127.0.0.1", port=5000, debug=False)