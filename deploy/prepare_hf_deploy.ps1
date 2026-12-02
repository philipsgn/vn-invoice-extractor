[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$HfUser,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$SpaceName,
    [string]$Branch = "hf-space"
)

$ErrorActionPreference = "Stop"

Write-Host "=== VNExtract: Prepare Gradio / ZeroGPU Space branch ($Branch) ===" -ForegroundColor Cyan

# 1. Require a clean main checkout so the deployment commit is reproducible.
$dirty = git status --porcelain
if ($LASTEXITCODE -ne 0) { throw "Unable to inspect Git working tree." }
if ($dirty) { throw "Working tree is not clean. Commit or stash changes on main first." }
$currentBranch = (git branch --show-current).Trim()
if ($currentBranch -ne "main") { throw "Run this script from main (current branch: $currentBranch)." }

# 2. Check Git LFS and model artifacts before switching branches.
git lfs version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Git LFS is required (git lfs install)." }
$reqPaths = @(
    "models/layoutlmv3_all_in_one/model.safetensors",
    "models/vietocr/vgg_transformer.pth"
)
foreach ($p in $reqPaths) {
    if (-not (Test-Path $p)) { throw "Missing required model weight: $p" }
}

$origBranch = $currentBranch
$hfUrl = "https://huggingface.co/spaces/$HfUser/$SpaceName"
$readmePath = "README.md"
$readmeContent = Get-Content -Path $readmePath -Raw -Encoding UTF8
$body = $readmeContent
if ($readmeContent.StartsWith("---")) {
    $end = [regex]::Match($readmeContent, "(?m)^---\s*$", [System.Text.RegularExpressions.RegexOptions]::None)
    if ($end.Success) {
        $second = [regex]::Match($readmeContent.Substring($end.Index + $end.Length), "(?m)^---\s*$")
        if ($second.Success) {
            $bodyStart = $end.Index + $end.Length + $second.Index + $second.Length
            $body = $readmeContent.Substring($bodyStart).TrimStart("`r", "`n")
        }
    }
}
$spaceHeader = @"
---
title: VNExtract
colorFrom: green
colorTo: blue
sdk: gradio
sdk_version: 5.49.1
python_version: 3.10.13
app_file: deploy/hf_space_app.py
---

"@

try {
    # Use a root commit so legacy binary blobs from the main history are not sent
    # to Spaces. Keep the app and model weights, but never publish invoice data,
    # Pilot credentials/submissions, benchmarks, or internal reports to a Space.
    git show-ref --verify --quiet "refs/heads/$Branch"
    if ($LASTEXITCODE -eq 0) {
        git branch -D $Branch
        if ($LASTEXITCODE -ne 0) { throw "Could not replace the previous local $Branch." }
    }
    git checkout --orphan $Branch
    if ($LASTEXITCODE -ne 0) { throw "Could not create orphan deployment branch $Branch." }

    git lfs install
    if ($LASTEXITCODE -ne 0) { throw "git lfs install failed." }
    git lfs track "models/**/*.safetensors" "models/**/*.bin" "models/**/*.pth" "*.png" "*.jpg" "*.jpeg"
    if ($LASTEXITCODE -ne 0) { throw "Could not configure Git LFS patterns." }

    [System.IO.File]::WriteAllText((Resolve-Path $readmePath), $spaceHeader + $body, [System.Text.UTF8Encoding]::new($false))
    Copy-Item -LiteralPath "deploy/requirements-zerogpu.txt" -Destination "requirements.txt" -Force

    git add -A
    git rm -r --cached --ignore-unmatch `
        inference/results `
        inference/real_invoices `
        inference/tmp `
        inference/web_app/extracted_json `
        inference/web_app/static/mau_hoa_don.png `
        extracted_json `
        data `
        pilot `
        docs/screenshots `
        docs/workspace `
        docs/archive `
        scratch `
        synthetic_invoices `
        credentials_tokens `
        '*.db' `
        '**/*.db'
    git add -f README.md requirements.txt deploy/hf_space_app.py deploy/requirements-zerogpu.txt
    git add -f models/layoutlmv3_all_in_one models/vietocr
    if ($LASTEXITCODE -ne 0) { throw "Could not stage the Gradio app and LFS artifacts." }
    git commit -m "Package VNExtract Gradio ZeroGPU Space"
    if ($LASTEXITCODE -ne 0) { throw "Could not commit the Gradio Space branch." }

    $remotes = git remote
    if ($remotes -contains "hf") { git remote set-url hf $hfUrl }
    else { git remote add hf $hfUrl }
    if ($LASTEXITCODE -ne 0) { throw "Could not configure the Hugging Face remote." }

    Write-Host "`n[OK] Branch '$Branch' is ready for a Gradio Space with ZeroGPU selected in Space Settings." -ForegroundColor Green
    Write-Host "     Review the branch, then push with: git push hf $Branch`:main --force" -ForegroundColor Yellow
}
finally {
    git checkout -f $origBranch | Out-Null
    git show-ref --verify --quiet "refs/heads/$Branch"
    if ($LASTEXITCODE -eq 0) {
        git checkout $Branch -- models/layoutlmv3_all_in_one models/vietocr | Out-Null
        git reset HEAD -- models/layoutlmv3_all_in_one models/vietocr | Out-Null
        foreach ($f in Get-ChildItem -Recurse -File models/layoutlmv3_all_in_one, models/vietocr) {
            if ($f.Length -lt 512) {
                $txt = Get-Content -Path $f.FullName -Raw -ErrorAction SilentlyContinue
                if ($txt -match "oid sha256:([0-9a-f]{64})") {
                    $oid = $Matches[1]
                    $lfsObj = Join-Path ".git\lfs\objects" (Join-Path $oid.Substring(0,2) (Join-Path $oid.Substring(2,2) $oid))
                    if (Test-Path $lfsObj) { Copy-Item -Force -Path $lfsObj -Destination $f.FullName }
                }
            }
        }
    }
}
