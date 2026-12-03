"""Synthetic Word generator for isolated automated tests only. Never imported by the API."""
import io
import zipfile

def example_document():
    """A generated fictional fixture, never a copy of confidential source data."""
    from xml.sax.saxutils import escape
    def p(text):return '<w:p><w:r><w:t xml:space="preserve">'+escape(text)+'</w:t></w:r></w:p>'
    def cell(text):return '<w:tc>'+''.join(p(line) for line in text.split('\n'))+'</w:tc>'
    rows=[['Product','Lab Report #','Current Test Date','Expiration','Spec'],
        ['Spin Test:\nFictional demo flywheel A\nFictional steel','FICT-IMPORT-101','01/31/2026','03/31/2027','Fictional class A'],
        ['Burst Test:\nFictional demo flywheel B\nFictional aluminum','FICT-IMPORT-101','02/01/2026','05/31/2027','Fictional class B'],
        ['Heat Test:\nFictional demo flywheel A\nFictional steel','FICT-IMPORT-202','','Unknown','Fictional class A']]
    xml='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+p('Manufacturer: Fictional Import Workshop')+p('SFI Specification: 1.1')+'<w:tbl>'+''.join('<w:tr>'+''.join(cell(c) for c in row)+'</w:tr>' for row in rows)+'</w:tbl></w:body></w:document>'
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo('[Content_Types].xml',(2026,1,1,0,0,0)),'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr(zipfile.ZipInfo('_rels/.rels',(2026,1,1,0,0,0)),'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr(zipfile.ZipInfo('word/document.xml',(2026,1,1,0,0,0)),xml)
    return output.getvalue()
