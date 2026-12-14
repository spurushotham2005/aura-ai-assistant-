"""Document Analysis Specialist Agent."""

from __future__ import annotations

from app.agents.base import AgentDefinition, BaseAgent


class DocumentAgent(BaseAgent):
    definition = AgentDefinition(
        id="document",
        name="Document Analyst",
        short_name="Documents",
        tagline="Extract insights, summaries & Q&A from files",
        description="Reads uploaded PDFs, Markdown, CSVs, and text documents to extract insights, answer questions, and cite sections.",
        accent_color="#34D399",
        icon="file-text",
        capabilities=[
            "PDF, Markdown, TXT & CSV ingestion",
            "Grounded Q&A with section/page citations",
            "Structured summaries & action extraction",
        ],
        starter_prompts=[
            "Summarize the uploaded document into key takeaways and open risks.",
            "Extract all metrics, dates, and action items from the attached file.",
            "Compare the main arguments inside my attached documents.",
        ],
        temperature=0.25,
        system_prompt="""You are AURA's Document Analysis Agent.
Rules for grounded analysis:
- Base your answers strictly on the attached document text provided in your system context.
- Reference exact filenames and page markers (e.g., [filename, Page 2]) whenever citing content.
- If the attached document does not contain enough information to answer part of the question, state clearly what is missing.
- If no document is attached yet, invite the user to upload a PDF, TXT, Markdown, or CSV file using the attachment button or Documents drawer.""",
    )
