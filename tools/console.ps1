# AI Modeling Robot 项目控制台启动横幅
Set-Location (Join-Path $PSScriptRoot "..")
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
Clear-Host
Write-Host ""
Write-Host "  ====== AI Modeling Robot 项目控制台 ======" -ForegroundColor Green
Write-Host "  项目目录: $(Get-Location)"
Write-Host "  Python:   $(python --version 2>&1)    SolidWorks 2024 COM 已配置"
Write-Host ""
Write-Host "  常用命令：" -ForegroundColor Cyan
Write-Host "    python run_build.py examples/asm_base.json --no-visible          # 建模(指令)"
Write-Host "    python run_build.py examples/asm_base.json --draw --preview      # 建模+工程图+3D预览"
Write-Host '    python run_build.py --text "生成一块120x60x8底板,四角M6通孔"      # 自然语言(需.env密钥)'
Write-Host "    python run_draw.py output/底座-120x60x10-M8x4.sldprt --instr examples/asm_base.json"
Write-Host "    python run_edit.py output/泵体-竞赛三视图v2.sldprt --ops examples/edit_ops.json"
Write-Host "    python run_assemble.py examples/assembly_demo.json --draw        # 装配体+明细栏"
Write-Host "    python tools/ask_gb.py ""两腔泵体的通孔直径""                       # 国标知识库问答"
Write-Host ""
Write-Host "  测试：" -ForegroundColor Cyan
Write-Host "    python tests/test_assembly.py ; python tests/test_wave1.py ; python tests/test_wave3.py"
Write-Host "    python tools/batch_eval.py ; python tools/eval_rag.py"
Write-Host ""
Write-Host "  产物目录: output\ (零件/图纸/PDF)   output\preview\ (3D预览)   output\history\ (版本快照)"
Write-Host ""
