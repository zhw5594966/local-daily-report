# Bundled components

- Indra OCR 1.1.2 is from Datalab under Apache-2.0. Its v1.1.0 models are unmodified and subject to the bundled model license and its section 5 use-based restrictions. See [Indra OCR source](https://github.com/datalab-to/indra), [original models](https://huggingface.co/datalab-to/indra-ocr/tree/v1.1.0), and [model license](/_internal/ocr/models/LICENSE.txt).
- Python 3.12 and OCR dependencies are distributed with their license notices under `_internal/ocr/runtime`.
- The desktop UI dynamically loads unmodified Qt and PySide6 6.8.3 libraries under LGPLv3. Their DLLs remain separate and replaceable by compatible builds. See the included LGPLv3 and GPLv3 texts, the [Qt 6.8.3 corresponding sources](https://download.qt.io/archive/qt/6.8/6.8.3/single/), [PySide6 6.8.3 source](https://github.com/qtproject/pyside-pyside-setup/tree/v6.8.3), and [Qt WebEngine third-party notices](https://doc.qt.io/qt-6.8/qtwebengine-licensing.html).
