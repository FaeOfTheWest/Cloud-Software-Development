import matplotlib.pyplot as plt
import tensorflow as tf
import json
from pathlib import Path

from tensorflow import keras
from keras import Sequential
from keras.layers import (
    Input,
    Dense,
    Flatten,
    Dropout,
    Conv2D,
    MaxPooling2D,
    BatchNormalization
)

BASE_DIR = Path(__file__).resolve().parent.parent

TRAIN_DIR = BASE_DIR / "train"
TEST_DIR = BASE_DIR / "test"

MODEL_DIR = BASE_DIR / "model"
MODEL_DIR.mkdir(exist_ok=True)

IMAGE_SIZE = (256, 256)
BATCH_SIZE = 32
EPOCHS = 10
SEED = 123

# Load training data (80%)
train_ds = tf.keras.utils.image_dataset_from_directory(
    TRAIN_DIR,
    validation_split=0.2,
    subset="training",
    seed=SEED,
    image_size=IMAGE_SIZE,
    batch_size=BATCH_SIZE,
    label_mode="binary"
)

# Load validation data (20%)
validation_ds = tf.keras.utils.image_dataset_from_directory(
    TRAIN_DIR,
    validation_split=0.2,
    subset="validation",
    seed=SEED,
    image_size=IMAGE_SIZE,
    batch_size=BATCH_SIZE,
    label_mode="binary"
)

# Load testing data
test_ds = tf.keras.utils.image_dataset_from_directory(
    TEST_DIR,
    image_size=IMAGE_SIZE,
    batch_size=BATCH_SIZE,
    label_mode="binary",
    shuffle=False
)

# Verify class ordering
class_names = train_ds.class_names
print("Class names:", class_names)

if len(class_names) != 2:
    raise ValueError("Expected exactly two training classes.")

if validation_ds.class_names != class_names:
    raise ValueError("Validation class ordering does not match training.")

if test_ds.class_names != class_names:
    raise ValueError("Test class ordering does not match training.")

#Preprocess images by normalizing pixel values to the range [0, 1]
def process(image, label):
    image = tf.cast(image / 255.0, tf.float32)
    return image, label

train_ds = train_ds.map(process)
validation_ds = validation_ds.map(process)
test_ds = test_ds.map(process)

# Improve loading performance
AUTOTUNE = tf.data.AUTOTUNE

train_ds = train_ds.prefetch(buffer_size=AUTOTUNE)
validation_ds = validation_ds.prefetch(buffer_size=AUTOTUNE)
test_ds = test_ds.prefetch(buffer_size=AUTOTUNE)

#build the CNN model
# Old model architecture
# model = Sequential([

#     Input(shape=(256, 256, 3)),

#     # First convolutional block
#     Conv2D(32, (3, 3), activation="relu"),
#     BatchNormalization(),
#     MaxPooling2D((2, 2)),

#     # Second convolutional block
#     Conv2D(64, (3, 3), activation="relu"),
#     BatchNormalization(),
#     MaxPooling2D((2, 2)),

#     # Third convolutional block
#     Conv2D(256, (3, 3), activation="relu"),
#     BatchNormalization(),
#     MaxPooling2D((2, 2)),

#     # Flatten feature maps
#     Flatten(),

#     # Fully connected layers
#     Dense(256, activation="relu"),
#     Dropout(0.5),

#     Dense(64, activation="relu"),
#     Dropout(0.3),

#     # Binary classification output
#     Dense(1, activation="sigmoid")
# ])

# model.summary()

# model.compile(
#     optimizer="adam",
#     loss="binary_crossentropy",
#     metrics=["accuracy"]
# )


# Small random changes help the model generalize to new images.
# These layers are active during training, not during prediction.
data_augmentation = tf.keras.Sequential(
    [
        tf.keras.layers.RandomFlip("horizontal"),
        tf.keras.layers.RandomRotation(0.05),
        tf.keras.layers.RandomZoom(0.1),
    ],
    name="data_augmentation",
)

# Load an image model with pretrained weights.
base_model = tf.keras.applications.MobileNetV2(
    input_shape=(256, 256, 3),
    include_top=False,
    weights="imagenet",
)

# Initially, train only the new classifier layers.
base_model.trainable = False

inputs = tf.keras.Input(shape=(256, 256, 3))

x = data_augmentation(inputs)

# The dataset and Flask server provide pixels in [0, 1].
# MobileNetV2 expects pixels in [-1, 1].
x = tf.keras.layers.Rescaling(scale=2.0, offset=-1.0)(x)

# Keep the pretrained model's batch normalization in inference mode.
x = base_model(x, training=False)

x = tf.keras.layers.GlobalAveragePooling2D()(x)
x = tf.keras.layers.Dropout(0.2)(x)
outputs = tf.keras.layers.Dense(1, activation="sigmoid")(x)

model = tf.keras.Model(inputs, outputs)
model.summary()

model.compile(
    optimizer=tf.keras.optimizers.Adam(learning_rate=0.001),
    loss="binary_crossentropy",
    metrics=["accuracy"],
)

# Save the epoch with the lowest validation loss.
checkpoint_path = MODEL_DIR / "best_transfer_model.keras"

checkpoint = tf.keras.callbacks.ModelCheckpoint(
    filepath=checkpoint_path,
    monitor="val_loss",
    save_best_only=True,
)

history = model.fit(
    train_ds,
    validation_data=validation_ds,
    epochs=EPOCHS,
    callbacks=[checkpoint],
)

# Evaluate and save the best validation checkpoint, not necessarily
# the model from the final epoch.
model = tf.keras.models.load_model(checkpoint_path)

test_loss, test_accuracy = model.evaluate(test_ds)

print("\nTest Results")
print("Test Loss:", test_loss)
print("Test Accuracy:", test_accuracy)

model.save(MODEL_DIR / "cat_dog_model.keras")

with (MODEL_DIR / "class_names.json").open("w", encoding="utf-8") as file:
    json.dump(class_names, file)

print("\nModel and class names saved successfully!")

plt.figure(figsize=(10, 5))

plt.plot(history.history["accuracy"], label="Training Accuracy")
plt.plot(history.history["val_accuracy"], label="Validation Accuracy")

plt.title("Model Accuracy")
plt.xlabel("Epoch")
plt.ylabel("Accuracy")
plt.legend()
plt.savefig("accuracy.png")
plt.show()

plt.figure(figsize=(10, 5))

plt.plot(history.history["loss"], label="Training Loss")
plt.plot(history.history["val_loss"], label="Validation Loss")

plt.title("Model Loss")
plt.xlabel("Epoch")
plt.ylabel("Loss")
plt.legend()
plt.savefig("loss.png")
plt.show()



print("\nModel saved successfully!")