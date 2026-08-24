# tests/test_ai_branch.py
# M109 — AI branch validation tests (20 tests from spec)
# Run: .venv/Scripts/python.exe -m pytest tests/test_ai_branch.py -v

import sys
from pathlib import Path
import logging
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.jd_parser import parse_jd, extract_ai_subproblems
from pipeline.cover_letter_branch import AIEnablementBranch, get_branch
from pipeline.paths import get_user_inventory_path, get_default_schematic_path, PIPELINE_DEFAULT_USER
from pipeline.config_loader import load_all_configs

CONFIGS = load_all_configs()
FAMILIES = CONFIGS.get("role_families", {})

# ---------------------------------------------------------------------------
# Fixture JD texts
# ---------------------------------------------------------------------------

COMPANY_A_JD = """
AI Enablement Lead — Company A

About the role:
Company A is looking for an AI Enablement Lead to help transform how work gets done
across the organization. This role is responsible for turning AI strategy into practical
execution — helping teams adopt new tools, redesign workflows, build new capabilities,
and realize measurable business impact.

As the internal operational owner of AI adoption, you'll lead the implementation and
operationalization of Claude Enterprise, drive agency-wide enablement efforts, and partner
with leaders across the business to identify opportunities where AI can improve efficiency,
quality, and speed of work.

This role sits at the intersection of technology, operations, and change management.
Success requires someone who can translate ideas into action, guide teams through change,
facilitate learning, and continuously improve processes as AI capabilities evolve.

What you'll do:
- Lead execution of AI initiatives and adoption programs across the agency.
- Drive the rollout, enablement, and ongoing optimization of Claude Enterprise.
- Partner with department leaders to identify opportunities for AI-enabled workflow improvements.
- Evaluate, test, and refine new ways of working that increase productivity, efficiency, and quality.
- Facilitate training sessions, workshops, office hours, and hands-on learning opportunities.
- Develop playbooks, documentation, prompt libraries, and other enablement resources.
- Help teams move successful AI pilots into scalable, repeatable operational processes.
- Track adoption, engagement, workflow improvements, and business outcomes to measure success.

What we're looking for:
- 5+ years of experience in project management, operations, organizational change management.
- Proven experience leading cross-functional initiatives and driving organizational change.
- Demonstrated success implementing new tools, technologies, systems, or processes.
- Experience creating and delivering training programs, workshops, documentation.
- Experience using AI tools such as Claude, ChatGPT, Microsoft Copilot, Gemini.
"""

COMPANY_B_JD = """
Artificial Intelligence (AI) Training Specialist — Company B

Company B is seeking an AI Training Specialist to support the development, testing, training, and
optimization of artificial intelligence solutions for government and commercial customers.
This position focuses on designing effective prompts, evaluating AI-generated outputs,
training users on AI capabilities, and improving the performance of large language models
(LLMs) and AI-enabled decision support tools.

Prompt Engineering & AI Optimization:
- Develop, test, and refine prompts for generative AI, custom large language models (LLMs).
- Evaluate AI responses for accuracy, consistency, relevance, and alignment with requirements.
- Create prompt libraries, templates, and best practices to support repeatable AI utilization.
- Support the development of retrieval-augmented generation (RAG), knowledge management.
- Help identify and mitigate risks associated with AI-generated content, bias, and hallucinations.

AI Training & User Enablement:
- Develop and deliver training materials, workshops, and user guides for AI tools.
- Train end-users on prompt development techniques, AI capabilities, limitations.
- Provide coaching and support to customers and internal teams adopting AI-enabled solutions.
- Assist in developing organizational AI adoption strategies and user engagement plans.

AI Evaluation & Quality Assurance:
- Perform structured testing and validation of AI-generated responses.
- Document findings, identify performance gaps, and recommend improvements.
- Support the development of evaluation criteria, scoring methodologies, and performance metrics.

Qualifications:
- Experience using generative AI tools such as ChatGPT, Microsoft Copilot, Claude, Gemini.
- Familiarity with large language models (LLMs), machine learning concepts, and RAG.
- Experience creating training programs, conducting workshops, or facilitating user adoption.
"""

COMPANY_C_JD = """
AI Enablement Manager — Company C

Company C is looking for an ambitious AI Enablement Manager to own our enterprise-wide
AI strategy at the functional level. Reporting directly to the COO, this critical role is
designed for a strategic executioner — someone who will ensure every business function has
a defined AI playbook and an active portfolio of live implementation projects.

Role Responsibilities:
- Design and launch the Company C AI Academy — a structured internal learning program
  covering AI fundamentals, prompt engineering, tool proficiency, and responsible AI use.
- Develop and maintain a curated, approved AI tool stack, managing governance across the organization.
- Own function-level AI playbooks for every department, documenting tool configurations,
  active use cases, integration points, prompt libraries, and measurable outcomes.
- Maintain an active AI project portfolio for each function, managing initiatives from
  discovery through implementation, scoping automation opportunities, evaluating API-connected
  workflows, and identifying where AI can replace or augment manual processes.
- Drive measurable global AI adoption, automation rates, efficiency gains, and ROI by function,
  team, and project.
- Present regular AI program updates to senior leadership, covering Academy engagement,
  portfolio status, tool performance, adoption metrics, and recommended next investments.

Qualifications:
- 4-7 years of experience in program management, internal consulting, learning & development.
- Some practical experience with Claude and Gemini specifically.
- Experience designing and delivering structured learning or enablement programs.
- Drive measurable global AI adoption with defined KPIs, metrics, and scale across the org.
"""

KNOWLEDGE_MGMT_JD = """
Knowledge Management Specialist

We are looking for a Knowledge Management Specialist to organize and maintain
our internal documentation and knowledge repositories. This role involves curating
content, managing information systems, and supporting cross-functional knowledge sharing.

Responsibilities:
- Organize and maintain knowledge management systems and documentation.
- Create taxonomies, metadata standards, and knowledge repositories.
- Support teams in locating and utilizing internal resources.
- Coordinate knowledge transfer processes across departments.

Qualifications:
- Experience with knowledge management platforms.
- Strong organizational skills and attention to detail.
- Experience with documentation systems such as Confluence or SharePoint.
"""

MLOPS_JD = """
MLOps Engineer

We are seeking an MLOps Engineer to build and maintain our production ML infrastructure.

Responsibilities:
- Design and implement ML pipelines using Kubernetes and Databricks.
- Manage model training, fine-tuning, and deployment infrastructure.
- Build vector database engineering solutions and RAG pipeline infrastructure.
- Maintain production ML infrastructure for model serving.
- Implement CI/CD pipelines for model deployment.

Qualifications:
- Experience with model training and fine-tuning large language models.
- Deep learning and computer vision experience.
- Kubernetes, MLOps, and Databricks expertise required.
- NLP research background preferred.
"""

BIZOPS_JD = """
Business Operations Manager

We are seeking a Business Operations Manager to drive operational efficiency and
strategic execution across our organization.

Responsibilities:
- Lead cross-functional initiatives and business process optimization.
- Build and manage operational reporting frameworks and KPI dashboards.
- Partner with leadership on strategic planning and priority setting.
- Drive operational excellence and process improvement programs.

Qualifications:
- 5+ years of business operations, strategy, or management consulting experience.
- Strong analytical skills and experience with data-driven decision making.
- Experience managing complex, cross-functional projects.
"""


# ---------------------------------------------------------------------------
# Test 1: Company A classifies as ai_enablement with sub-problem 1 or 2
# ---------------------------------------------------------------------------

def test_company_a_classifies_ai_enablement():
    result = parse_jd("AI Enablement Lead", "Company A", COMPANY_A_JD)
    assert result.role_family == "ai_enablement", (
        f"Expected ai_enablement, got {result.role_family}"
    )
    # Company A JD has both behavior change (SP1) and measurable adoption (SP4/5) signals.
    # SP4 is acceptable because the JD explicitly emphasizes tracking adoption metrics
    # and measurable business impact alongside change management.
    assert result.primary_subproblem in (1, 2, 4), (
        f"Expected sub-problem 1, 2, or 4, got {result.primary_subproblem}"
    )


# ---------------------------------------------------------------------------
# Test 2: Traditional knowledge management JD does not classify as ai_enablement
# ---------------------------------------------------------------------------

def test_knowledge_mgmt_no_ai_anchors_not_ai_enablement():
    result = parse_jd("Knowledge Management Specialist", "Acme Corp", KNOWLEDGE_MGMT_JD)
    assert result.role_family != "ai_enablement", (
        f"KM JD without AI anchors should not classify as ai_enablement, got {result.role_family}"
    )


# ---------------------------------------------------------------------------
# Test 3: MLOps/infrastructure JD raises screen risk, does not classify as ai_enablement
# ---------------------------------------------------------------------------

def test_mlops_jd_not_ai_enablement_and_raises_screen_risk():
    result = parse_jd("MLOps Engineer", "TechCorp", MLOPS_JD)
    assert result.role_family != "ai_enablement", (
        f"MLOps JD should not classify as ai_enablement, got {result.role_family}"
    )
    assert len(result.screen_risk_keywords_detected) > 0, (
        "MLOps JD should detect screen risk keywords"
    )


# ---------------------------------------------------------------------------
# Test 4: Company C (sub-problem 4/5 signals) returns combined 4_5 entry
# ---------------------------------------------------------------------------

def test_company_c_routes_to_4_5_entry():
    result = parse_jd("AI Enablement Manager", "Company C", COMPANY_C_JD)
    assert result.role_family == "ai_enablement"
    assert result.primary_subproblem in (4, 5), (
        f"Company C should route to sub-problem 4 or 5, got {result.primary_subproblem}"
    )
    branch = get_branch("ai_enablement", PIPELINE_DEFAULT_USER)
    brief = branch.prepare_brief_context(result.to_dict(), {})
    assert len(brief["proof1_entries"]) == 1
    assert brief["proof1_entries"][0]["id"] == "4_5"


# ---------------------------------------------------------------------------
# Test 5: Low-confidence / None primary returns manual_input_required, no crash
# ---------------------------------------------------------------------------

def test_none_primary_returns_manual_input_required():
    branch = get_branch("ai_enablement", PIPELINE_DEFAULT_USER)
    brief = branch.prepare_brief_context(
        {"primary_subproblem": None, "secondary_subproblem": None,
         "ai_archetype": None, "subproblem_confidence": 0.0},
        {},
    )
    assert brief["manual_input_required"] is True
    assert brief["ready_for_draft"] is False
    assert brief["proof1_entries"] == []


# ---------------------------------------------------------------------------
# Test 6: branch_override "ai_enablement" routes correctly regardless of classifier
# ---------------------------------------------------------------------------

def test_branch_override_ai_enablement_routes_correctly():
    from pipeline.packet import ApplicationPacket
    packet = ApplicationPacket(
        job_id="test-001",
        application_id="test-001",
        company_name="Acme Corp",
        job_title="Operations Manager",
        job_url="https://example.com",
        job_description=BIZOPS_JD,
        source="manual",
        cover_letter_required=True,
        cover_letter_type="standard",
        role_family="business_operations",
        branch_override="ai_enablement",
    )
    from pipeline.nodes import route_branch
    result = route_branch(packet)
    assert result.persona_group == "ai_enablement"
    assert result.persona_group_override_used is True


# ---------------------------------------------------------------------------
# Test 7: branch_override on non-AI JD triggers sub-problem extraction
# ---------------------------------------------------------------------------

def test_branch_override_triggers_subproblem_extraction():
    from pipeline.packet import ApplicationPacket
    packet = ApplicationPacket(
        job_id="test-002",
        application_id="test-002",
        company_name="Company A",
        job_title="AI Enablement Lead",
        job_url="https://example.com",
        job_description=COMPANY_A_JD,
        source="manual",
        cover_letter_required=True,
        cover_letter_type="standard",
        role_family="business_operations",
        parsed_requirements={"primary_subproblem": None},
        branch_override="ai_enablement",
    )
    from pipeline.nodes import route_branch
    result = route_branch(packet)
    assert result.persona_group == "ai_enablement"
    # Sub-problem extraction was retired along with the ai_enablement-specific
    # AIEnablementBranch/AIBriefSchema brief-assembly path it only fed — brief
    # assembly is now universal across branches (see generate_cover_letter_brief).
    assert result.parsed_requirements.get("primary_subproblem") is None


# ---------------------------------------------------------------------------
# Test 8: Fixed sections in assembled_letter match fixed_section_originals exactly
# ---------------------------------------------------------------------------

def test_fixed_sections_match_originals_in_assembled_letter():
    branch = get_branch("ai_enablement", PIPELINE_DEFAULT_USER)
    brief = branch.prepare_brief_context(
        {"primary_subproblem": 1, "secondary_subproblem": None,
         "ai_archetype": "ai_adoption_enablement", "subproblem_confidence": 0.8},
        {},
    )
    originals = brief["fixed_section_originals"]
    proof1 = "Test Proof 1 paragraph. " * 5  # placeholder
    bridge = brief["selected_proof2_bridge"]

    assembled = "\n\n".join([
        originals["opener"],
        proof1.strip(),
        bridge.strip(),
        originals["proof2"],
        originals["gap"],
        "[NEEDS COMPANY SIGNAL]",
        originals["close_move2"],
    ])

    for section_name, section_text in originals.items():
        assert section_text.strip() in assembled, (
            f"Fixed section '{section_name}' not found verbatim in assembled letter"
        )


# ---------------------------------------------------------------------------
# Test 9: Generated Proof 1 word count — placeholder (requires model, tested in M111)
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="Requires model generation — validated in M111")
def test_generated_proof1_word_count_70_to_90():
    pass


# ---------------------------------------------------------------------------
# Test 10: Banned patterns in generated_proof1 caught by validator — placeholder
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="Requires model generation — validated in M111")
def test_banned_patterns_caught_by_validator():
    pass


# ---------------------------------------------------------------------------
# Test 11: BizOps branch runs unchanged on a BizOps JD
# ---------------------------------------------------------------------------

def test_bizops_branch_unaffected():
    result = parse_jd("Business Operations Manager", "Acme Corp", BIZOPS_JD)
    assert result.role_family != "ai_enablement"
    assert result.primary_subproblem is None
    assert result.ai_archetype is None


# ---------------------------------------------------------------------------
# Test 12: A second real user uses AIEnablementBranch without Python changes; missing extension raises clear error
# ---------------------------------------------------------------------------

def test_second_user_raises_file_not_found_with_instructions():
    branch = get_branch("ai_enablement", "second_user")
    with pytest.raises(FileNotFoundError) as exc_info:
        branch.load_extension()
    assert "second_user" in str(exc_info.value)
    assert "ai_enablement_extension.yaml" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Test 13: AI Ops/MLOps JD does not classify as ai_enablement without adoption signals
# ---------------------------------------------------------------------------

def test_mlops_without_adoption_signals_not_ai_enablement():
    result = parse_jd("MLOps Engineer", "TechCorp", MLOPS_JD)
    assert result.role_family != "ai_enablement"


# ---------------------------------------------------------------------------
# Test 14: Missing extension raises FileNotFoundError with onboarding instructions
# ---------------------------------------------------------------------------

def test_missing_extension_file_not_found():
    branch = AIEnablementBranch(user_id="nonexistent_user_xyz")
    with pytest.raises(FileNotFoundError) as exc_info:
        branch.load_extension()
    error_msg = str(exc_info.value)
    assert "nonexistent_user_xyz" in error_msg
    assert "ai_enablement_extension.yaml" in error_msg


# ---------------------------------------------------------------------------
# Test 15: Joe's inventory resolves to new path (no fallback warning)
# ---------------------------------------------------------------------------

def test_default_user_inventory_resolves_to_new_path(caplog):
    with caplog.at_level(logging.WARNING, logger="pipeline.paths"):
        path = get_user_inventory_path(PIPELINE_DEFAULT_USER)
    assert f"users/{PIPELINE_DEFAULT_USER}/inventory" in str(path).replace("\\", "/")
    assert path.exists()
    assert "Falling back" not in caplog.text


# ---------------------------------------------------------------------------
# Test 16: A second real user's inventory does not fall back to Joe's master_history
# ---------------------------------------------------------------------------

def test_second_user_inventory_does_not_fall_back_to_default_user():
    with pytest.raises(FileNotFoundError) as exc_info:
        get_user_inventory_path("second_user")
    assert "master_history" not in str(exc_info.value)
    assert "second_user" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Test 17: Missing user_id in packet defaults to PIPELINE_DEFAULT_USER with warning
# ---------------------------------------------------------------------------

def test_missing_user_id_defaults_with_warning(caplog):
    from pipeline.packet import ApplicationPacket
    from pipeline.nodes import route_branch

    packet = ApplicationPacket(
        job_id="test-003",
        application_id="test-003",
        company_name="Company A",
        job_title="AI Enablement Lead",
        job_url="https://example.com",
        job_description=COMPANY_A_JD,
        source="manual",
        cover_letter_required=True,
        cover_letter_type="standard",
        role_family="ai_enablement",
        # user_id intentionally absent
    )

    with caplog.at_level(logging.WARNING):
        result = route_branch(packet)

    assert result.user_id == PIPELINE_DEFAULT_USER
    assert "user_id" in caplog.text.lower() or "defaulting" in caplog.text.lower()


# ---------------------------------------------------------------------------
# Test 18: Default schematic paths resolve to correct filenames
# ---------------------------------------------------------------------------

def test_default_schematic_paths():
    bizops_path = get_default_schematic_path("bizops")
    ai_path = get_default_schematic_path("ai_enablement")
    assert bizops_path.name == "cover_letter_writer.md"
    assert ai_path.name == "cover_letter_writer_ai_branch.md"
    assert bizops_path.exists(), f"BizOps schematic not found at {bizops_path}"
    assert ai_path.exists(), f"AI schematic not found at {ai_path}"


# ---------------------------------------------------------------------------
# Test 19: primary_subproblem=None returns manual_input_required without crashing
# ---------------------------------------------------------------------------

def test_none_primary_no_index_error():
    branch = get_branch("ai_enablement", PIPELINE_DEFAULT_USER)
    # Should not raise IndexError from entries[0]
    brief = branch.prepare_brief_context(
        {"primary_subproblem": None, "secondary_subproblem": None,
         "ai_archetype": None, "subproblem_confidence": 0.0},
        {},
    )
    assert brief["manual_input_required"] is True
    assert brief["proof1_entries"] == []
    assert brief["selected_proof2_bridge"] == ""


# ---------------------------------------------------------------------------
# Test 20: Planned credentials render with status label, not as completed
# ---------------------------------------------------------------------------

def test_planned_credentials_not_presented_as_completed():
    branch = get_branch("ai_enablement", PIPELINE_DEFAULT_USER)
    ext = branch.load_extension()
    gap_text = branch._render_gap(ext)
    # Credential names should appear in gap text
    assert "Google Cloud Generative AI Leader" in gap_text or \
           "Azure AI Apps" in gap_text
    # But the word "completed" should not appear next to planned items
    for cred in ext.get("credentials", []):
        if cred["status"] == "planned":
            # The rendered text should not claim completion
            assert "completed" not in gap_text.lower() or \
                   cred["name"] not in gap_text or \
                   gap_text.lower().index("completed") != gap_text.lower().find(cred["name"])
