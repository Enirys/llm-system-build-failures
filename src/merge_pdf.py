from PyPDF2 import PdfMerger

merger = PdfMerger()
for pdf in ["presentation.pdf", "DGA1032_Syrine-4.pdf"]:
    merger.append(pdf)

merger.write("KHELIFI-SYRINE-KHES24289801.pdf")
merger.close()
