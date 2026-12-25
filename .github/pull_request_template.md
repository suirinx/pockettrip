## Summary
- What does this PR change and why?

## Verification Checklist
- [ ] `uv lock --check` passes
- [ ] `node --test .agents/skills/travel-planner/tests/test_handbook_js.cjs` passes
- [ ] `uv run --frozen python -X utf8 -m unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py" -v` passes
- [ ] End-to-end `validate -> draft -> final -> verify` passes on synthetic demo(s)
- [ ] Zero personal files, real trip credentials, PNRs, or EXIF/GPS-bearing personal photos included
- [ ] Bilingual UI (`en` & `zh`) checked if any UI chrome changed
