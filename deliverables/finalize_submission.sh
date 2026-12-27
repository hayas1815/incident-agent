#!/bin/sh
# Assemble final submission folder extras after `make submission` + deliverables built.
set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
SUB="$ROOT/submission"
for required in \
  "$ROOT/deliverables/Team_EiGen_Presentation.pptx" \
  "$ROOT/deliverables/Team_EiGen_Presentation.pdf" \
  "$ROOT/deliverables/Team_EiGen_Demo.mp4" \
  "$ROOT/deliverables/Team_EiGen_Final_Demo.mp4" \
  "$ROOT/docs/Technical_Design_Document.pdf" \
  "$ROOT/deliverables/SOURCE_CODE.md" \
  "$ROOT/deliverables/SUBMISSION_CHECKLIST.md" \
  "$ROOT/deliverables/README_SUBMISSION.md" \
  "$ROOT/deliverables/SUBMISSION_FORM_ANSWERS.md"; do
  if [ ! -f "$required" ]; then
    echo "ERROR: missing required deliverable: $required" >&2
    echo "Rebuild deliverables first (see docs/SUBMISSION_READINESS.md)." >&2
    exit 1
  fi
done
mkdir -p "$SUB/docs" "$SUB/demo"
cp "$ROOT/deliverables/Team_EiGen_Presentation.pptx" "$SUB/docs/Team_EiGen_Presentation.pptx"
cp "$ROOT/deliverables/Team_EiGen_Presentation.pdf" "$SUB/docs/Team_EiGen_Presentation.pdf"
cp "$ROOT/deliverables/Team_EiGen_Demo.mp4" "$SUB/demo/Team_EiGen_Demo.mp4"
cp "$ROOT/deliverables/Team_EiGen_Final_Demo.mp4" "$SUB/demo/Team_EiGen_Final_Demo.mp4"
cp "$ROOT/docs/Technical_Design_Document.pdf" "$SUB/docs/Technical_Design_Document.pdf"
cp "$ROOT/deliverables/SOURCE_CODE.md" "$SUB/SOURCE_CODE.md"
cp "$ROOT/deliverables/SUBMISSION_CHECKLIST.md" "$SUB/SUBMISSION_CHECKLIST.md"
cp "$ROOT/deliverables/README_SUBMISSION.md" "$SUB/README_SUBMISSION.md"
cp "$ROOT/deliverables/SUBMISSION_FORM_ANSWERS.md" "$SUB/SUBMISSION_FORM_ANSWERS.md"
git archive --format=zip --output="$SUB/incident-agent-source.zip" HEAD
rm -f "$ROOT/deliverables/Team_EiGen_Submission.zip"
(cd "$SUB" && zip -qr "$ROOT/deliverables/Team_EiGen_Submission.zip" . -x "*.DS_Store")
echo "Finalized $SUB:"
find "$SUB" -maxdepth 2 -type f | sort
