"""
EPUB to TXT Converter - Ứng dụng Desktop chuyển đổi file EPUB sang nhiều file TXT.
Sử dụng PyQt5 + ebooklib + BeautifulSoup4.
"""

import json
import os
import sys
from pathlib import Path

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSpinBox, QFileDialog, QMessageBox,
    QTextEdit
)
from PyQt5.QtCore import QThread, pyqtSignal, Qt

CONFIG_FILE = Path(__file__).resolve().parent / "config.json"

from ebooklib import epub
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Luồng xử lý nền (QThread) -- giúp giao diện không bị đơ khi xử lý file lớn
# ---------------------------------------------------------------------------

class ConvertWorker(QThread):
    """Worker chạy trong luồng riêng để chuyển đổi EPUB -> TXT."""

    # Tín hiệu để giao tiếp với GUI (main thread)
    progress = pyqtSignal(str)   # Gửi thông điệp trạng thái
    finished = pyqtSignal(bool, str)  # Gửi kết quả cuối cùng (thành công?, thông báo)

    def __init__(self, epub_path: str, chapters_per_file: int, output_dir: str, insert_text: str = ""):
        super().__init__()
        self.epub_path = epub_path
        self.chapters_per_file = chapters_per_file
        self.output_dir = output_dir
        self.insert_text = insert_text

    # ------------------------------------------------------------------
    def run(self):
        """Hàm chính chạy khi QThread.start() được gọi."""
        try:
            self._convert()
        except Exception as e:
            self.finished.emit(False, f"Lỗi không xác định:\n{str(e)}")

    # ------------------------------------------------------------------
    def _convert(self):
        """Logic chuyển đổi chính."""
        # --- 1. Mở file EPUB ---
        self.progress.emit("Đang mở file EPUB...")
        try:
            book = epub.read_epub(self.epub_path)
        except Exception as e:
            self.finished.emit(False, f"Không thể đọc file EPUB:\n{str(e)}")
            return

        # --- 2. Duyệt qua các document bên trong EPUB ---
        self.progress.emit("Đang trích xuất nội dung...")
        documents = list(book.get_items_of_type(9))  # ITEM_DOCUMENT = 9

        if not documents:
            self.finished.emit(False, "File EPUB không chứa nội dung văn bản nào.")
            return

        # --- 3. Trích xuất và lọc chương ---
        chapters = []  # Mỗi phần tử là chuỗi text của 1 chương
        for idx, item in enumerate(documents):
            try:
                # Đọc nội dung HTML thô từ item
                content = item.get_content().decode("utf-8", errors="ignore")
            except Exception:
                # Nếu không decode được utf-8, thử bỏ qua
                continue

            # Dùng BeautifulSoup để strip hết thẻ HTML, lấy plain text
            soup = BeautifulSoup(content, "html.parser")
            text = soup.get_text()

            # Chuẩn hóa khoảng trắng: gộp nhiều dòng trắng thành 1,
            # nhưng vẫn giữ cấu trúc ngắt dòng
            lines = []
            for line in text.splitlines():
                stripped = line.strip()
                if stripped:
                    lines.append(stripped)
            clean_text = "\n".join(lines)

            # --- Bộ lọc thông minh: bỏ qua trang rác (< 50 ký tự) ---
            if len(clean_text) > 50:
                chapters.append(clean_text)
                self.progress.emit(f"Đã đọc chương: {len(chapters)}")

        if not chapters:
            self.finished.emit(False, "Không tìm thấy chương nào có nội dung > 50 ký tự.")
            return

        # --- 4. Gom nhóm chương theo số lượng người dùng chọn ---
        self.progress.emit("Đang ghi file TXT...")

        # Lấy đường dẫn thư mục output (người dùng tự chọn)
        src_path = Path(self.epub_path)
        output_dir = Path(self.output_dir)
        base_name = src_path.stem  # Tên file không có đuôi .epub

        n = self.chapters_per_file
        total_parts = (len(chapters) + n - 1) // n  # Làm tròn lên

        separator = "\n\n==================================================\n\n"

        for part_idx in range(total_parts):
            start = part_idx * n
            end = min(start + n, len(chapters))
            group = chapters[start:end]

            # Ghép các chương trong nhóm, phân cách bằng separator
            # Chèn đoạn text yêu cầu sau mỗi 5 chương (trước chương thứ 6, 11, 16...)
            parts = []
            for local_idx, chapter in enumerate(group):
                global_idx = start + local_idx
                if self.insert_text and global_idx > 0 and global_idx % 5 == 0:
                    parts.append(self.insert_text)
                parts.append(chapter)
            body = separator.join(parts)

            # Tên file: <tên_gốc>_Phan_<N>.txt
            output_name = f"{base_name}_Phan_{part_idx + 1}.txt"
            output_path = output_dir / output_name

            try:
                with open(output_path, "w", encoding="utf-8") as f:
                    f.write(body)
            except Exception as e:
                self.finished.emit(False, f"Lỗi khi ghi file {output_name}:\n{str(e)}")
                return

            self.progress.emit(f"Đã lưu: {output_name}")

        # --- 5. Hoàn tất ---
        self.finished.emit(
            True,
            f"Hoàn tất!\n"
            f"Tổng số chương: {len(chapters)}\n"
            f"Số file TXT: {total_parts}\n"
            f"Thư mục lưu: {output_dir}"
        )


# ---------------------------------------------------------------------------
# Cửa sổ chính (Main Window)
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.epub_path = ""          # Đường dẫn file EPUB đã chọn
        self.output_dir = ""         # Thư mục lưu file TXT (rỗng = cùng thư mục EPUB)
        self.insert_text = self._load_config()
        self.worker: ConvertWorker | None = None
        self._init_ui()

    # ------------------------------------------------------------------
    def _init_ui(self):
        """Dựng giao diện."""
        self.setWindowTitle("EPUB → TXT Converter")
        self.setMinimumSize(550, 250)

        # Widget trung tâm
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(12)

        # ---- Hàng 1: Chọn file EPUB ----
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("File EPUB:"))

        self.lbl_path = QLabel("(Chưa chọn file)")
        self.lbl_path.setStyleSheet("color: gray;")
        row1.addWidget(self.lbl_path, 1)

        self.btn_browse = QPushButton("Duyệt...")
        self.btn_browse.clicked.connect(self._on_browse)
        row1.addWidget(self.btn_browse)
        layout.addLayout(row1)

        # ---- Hàng 2: Thư mục output ----
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Thư mục lưu TXT:"))

        self.lbl_output = QLabel("(Cùng thư mục EPUB)")
        self.lbl_output.setStyleSheet("color: gray;")
        row2.addWidget(self.lbl_output, 1)

        self.btn_output = QPushButton("Chọn...")
        self.btn_output.clicked.connect(self._on_select_output)
        row2.addWidget(self.btn_output)
        layout.addLayout(row2)

        # ---- Hàng 3: Đoạn text chèn sau mỗi 5 chương ----
        self.txt_insert = QTextEdit()
        self.txt_insert.setPlaceholderText("Nhập đoạn text chèn sau mỗi 5 chương...")
        self.txt_insert.setPlainText(self.insert_text)
        self.txt_insert.setMaximumHeight(80)
        self.txt_insert.textChanged.connect(self._on_insert_text_changed)
        layout.addWidget(QLabel("Đoạn text chèn sau mỗi 5 chương:"))
        layout.addWidget(self.txt_insert)

        # ---- Hàng 4: Số chương mỗi file ----
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Số chương mỗi file:"))

        self.spin_chapters = QSpinBox()
        self.spin_chapters.setRange(1, 9999)
        self.spin_chapters.setValue(50)
        row3.addWidget(self.spin_chapters)

        row3.addStretch(1)
        layout.addLayout(row3)

        # ---- Hàng 5: Nút Bắt đầu ----
        self.btn_start = QPushButton("▶  Bắt đầu")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.setStyleSheet("font-weight: bold;")
        self.btn_start.clicked.connect(self._on_start)
        layout.addWidget(self.btn_start)

        # ---- Hàng 6: Trạng thái / Tiến độ ----
        self.lbl_status = QLabel("Sẵn sàng.")
        self.lbl_status.setAlignment(Qt.AlignCenter)
        self.lbl_status.setStyleSheet("color: #333; padding: 4px;")
        layout.addWidget(self.lbl_status)

        layout.addStretch(1)

    # ------------------------------------------------------------------
    #                           Event Handlers
    # ------------------------------------------------------------------
    def _on_browse(self):
        """Mở hộp thoại chọn file EPUB."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file EPUB",
            "",
            "EPUB Files (*.epub);;All Files (*)"
        )
        if path:
            self.epub_path = path
            self.lbl_path.setText(path)
            self.lbl_path.setStyleSheet("color: black;")
            self.lbl_status.setText("Đã chọn file. Nhấn 'Bắt đầu' để xử lý.")

    # ------------------------------------------------------------------
    def _on_select_output(self):
        """Mở hộp thoại chọn thư mục lưu file TXT."""
        folder = QFileDialog.getExistingDirectory(
            self,
            "Chọn thư mục lưu file TXT",
            self.output_dir or ""
        )
        if folder:
            self.output_dir = folder
            self.lbl_output.setText(folder)
            self.lbl_output.setStyleSheet("color: black;")

    # ------------------------------------------------------------------
    def _on_start(self):
        """Xử lý khi người dùng nhấn nút Bắt đầu."""
        # Kiểm tra file đã được chọn chưa
        if not self.epub_path:
            QMessageBox.warning(self, "Chưa chọn file", "Vui lòng chọn một file EPUB trước.")
            return

        # Xác định thư mục output
        out_dir = self.output_dir if self.output_dir else str(Path(self.epub_path).parent)

        # Vô hiệu hóa nút để tránh nhấn nhiều lần
        self.btn_start.setEnabled(False)
        self.btn_browse.setEnabled(False)
        self.btn_output.setEnabled(False)
        self.lbl_status.setText("Đang xử lý...")

        # Tạo worker và chạy trong luồng riêng
        chapters_per_file = self.spin_chapters.value()
        insert_text = self.txt_insert.toPlainText().strip()
        self.worker = ConvertWorker(self.epub_path, chapters_per_file, out_dir, insert_text)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

    # ------------------------------------------------------------------
    def _on_progress(self, message: str):
        """Cập nhật label trạng thái khi worker gửi tín hiệu."""
        self.lbl_status.setText(message)

    # ------------------------------------------------------------------
    def _on_finished(self, success: bool, message: str):
        """Xử lý khi worker hoàn tất."""
        self.btn_start.setEnabled(True)
        self.btn_browse.setEnabled(True)
        self.btn_output.setEnabled(True)

        if success:
            self.lbl_status.setText("Hoàn tất!")
            QMessageBox.information(self, "Thành công", message)
        else:
            self.lbl_status.setText("Đã xảy ra lỗi.")
            QMessageBox.critical(self, "Lỗi", message)

    # ------------------------------------------------------------------
    def _load_config(self) -> str:
        """Đọc đoạn text chèn đã lưu từ config.json."""
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return data.get("insert_text", "")
            except Exception:
                return ""
        return ""

    # ------------------------------------------------------------------
    def _save_config(self, text: str):
        """Lưu đoạn text chèn vào config.json."""
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump({"insert_text": text}, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _on_insert_text_changed(self):
        """Lưu lại đoạn text khi người dùng thay đổi."""
        self.insert_text = self.txt_insert.toPlainText()
        self._save_config(self.insert_text)


# ---------------------------------------------------------------------------
#                               Entry Point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())
