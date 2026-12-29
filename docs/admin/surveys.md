# Surveys (Admin Guide)

How to create, configure, and manage surveys. For staff tasks (assigning surveys, entering responses, viewing results), see [Surveys -- Staff Guide](../surveys.md).

---

## Table of Contents

1. [Turning On Surveys](#turning-on-surveys)
2. [Creating a Survey](#creating-a-survey)
3. [Adding Questions](#adding-questions)
4. [Question Types](#question-types)
5. [Activating a Survey](#activating-a-survey)
6. [Importing a Survey from CSV](#importing-a-survey-from-csv)
7. [Shareable Survey Links](#shareable-survey-links)
8. [Closing or Archiving a Survey](#closing-or-archiving-a-survey)
9. [Who Can Read Answers](#who-can-read-answers)
10. [Tips & Common Questions](#tips--common-questions)

---

## Turning On Surveys

Surveys are turned off by default. An admin needs to enable them:

1. Go to **Admin -> Settings** (or **Manage -> Settings** if you see "Manage" instead of "Admin")
2. Find the **Features** section
3. Turn on **Surveys**
4. Click **Save**

Once enabled, "Surveys" will appear in the Admin/Manage dropdown menu in the navigation bar.

---

## Creating a Survey

1. In the navigation bar, open the **Admin** (or **Manage**) dropdown
2. Click **Surveys**
3. Click the **New Survey** button
4. Fill in the details:

| Field | What to enter |
|-------|---------------|
| **Survey name** | A clear name, e.g., "Client Satisfaction Survey 2025" |
| **Survey name (French)** | Optional French translation of the name |
| **Description** | A brief explanation of the survey's purpose (participants see this) |
| **Description (French)** | Optional French translation |
| **Anonymous survey** | Check this if responses should never be linked to a participant file |
| **Visible in participant portal** | Uncheck to hide this survey from the portal (staff-only) |

5. **Add at least one section.** Every survey needs at least one section. A section is just a group of related questions.

    - Give the section a **title** (e.g., "General Feedback")
    - Optionally add **instructions** that appear at the top of the section
    - Set the **display order** (lower numbers appear first)
    - Turn on **Start new page** if you want this section on its own page

6. Click **Create Survey**

Your survey is now saved as a **Draft**. You'll be taken to the Questions page to add questions.

---

## Adding Questions

After creating a survey, you'll see the **Questions** page. Each section is shown with its existing questions and an "Add question" area.

1. Click the **Add question** dropdown under the section where you want the question
2. Fill in:
   - **Question text** -- the question as participants will see it
   - **Question text (French)** -- optional French translation
   - **Question type** -- see [Question Types](#question-types) below
   - **Display order** -- controls the order of questions within the section
   - **Required** -- check this if the question must be answered
   - **Options** -- for choice or rating questions, type one option per line
3. Click **Add Question**

Repeat for each question you want to add. You can remove a question by clicking the X button next to it.

---

## Question Types

| Type | What it looks like | When to use it |
|------|-------------------|----------------|
| **Short text** | A single-line text box | Names, brief answers |
| **Long text** | A large text area | Detailed comments, feedback |
| **Single choice** | Radio buttons -- pick one | "How satisfied are you?" with options like Very Satisfied, Satisfied, etc. |
| **Multiple choice** | Checkboxes -- pick any number | "Which services did you use?" (select all that apply) |
| **Rating scale** | A row of labelled options | Likert scales (1-5, Strongly Disagree to Strongly Agree) |
| **Yes / No** | A dropdown with Yes and No | Simple binary questions |

### Adding Options for Choice Questions

For **single choice**, **multiple choice**, and **rating scale** questions, you need to provide the answer options. Type them in the **Options** box, **one per line**:

```
Strongly agree
Agree
Neutral
Disagree
Strongly disagree
```

---

## Activating a Survey

A new survey starts as a **Draft**. While it's a draft, you can edit sections, add/remove questions, and make changes freely.

When you're ready for the survey to be used:

1. Go to the survey's **Questions** page
2. Click **Activate this survey**

Or from the survey's detail page:

1. Click the **Activate** button

Once active, the survey:
- Appears in the list of available surveys for staff to assign
- Can be assigned to participants
- Shows up in the participant portal (if portal-visible)

**Tip:** You can still edit questions on an active survey, but be careful -- changing questions after people have already responded can make the data harder to compare.

---

## Importing a Survey from CSV

If you have a survey prepared in a spreadsheet, you can import it all at once instead of adding questions one by one.

1. Go to **Admin -> Surveys** (or **Manage -> Surveys**)
2. Click **Import from CSV**
3. Enter a **Survey name** (and optional French name)
4. Upload your CSV file
5. Click **Import**

### CSV File Format

Your CSV file should have these columns:

| Column | Required? | What to put in it |
|--------|-----------|-------------------|
| section | Yes | Section name -- rows with the same section name are grouped together |
| question | Yes | The question text |
| type | No | `short_text`, `long_text`, `single_choice`, `multiple_choice`, `rating_scale`, or `yes_no` (defaults to `short_text`) |
| required | No | `yes` or `no` |
| options | No | For choice questions, separate options with semicolons: `Agree;Neutral;Disagree` |
| instructions | No | Instructions shown at the top of a section |
| page_break | No | `yes` to start a new page at this section |
| section_fr | No | French section name |
| question_fr | No | French question text |
| options_fr | No | French options, semicolon-separated |

### Example CSV

```csv
section,question,type,required,options
General Feedback,How satisfied are you with our services?,single_choice,yes,Very satisfied;Satisfied;Neutral;Dissatisfied;Very dissatisfied
General Feedback,What did you find most helpful?,long_text,no,
Suggestions,Would you recommend us to others?,yes_no,yes,
Suggestions,Any suggestions for improvement?,long_text,no,
```

The imported survey will be created as a **Draft** so you can review the questions before activating it.

---

## Shareable Survey Links

Shareable links let anyone complete a survey through a public URL -- no portal account or login required. This is useful for collecting feedback from people who aren't enrolled as participants.

### Creating a shareable link

1. Go to **Admin -> Surveys** (or **Manage -> Surveys**)
2. Click on the survey name
3. Click **Manage Links** (or find the Links section on the survey detail page)
4. Click **Create Link**
5. Configure:
   - **Identified or anonymous** -- whether responses are linked to a participant record
   - **Expiry date** -- optional deadline after which the link stops accepting responses
6. Click **Create**
7. Copy the generated URL and share it

### How it works

- Each link has a unique token in the URL
- The survey form works the same as the portal version (with several pages if you chose that)
- Responses are marked as "Link" in the submission channel so you can distinguish them from portal and staff-entered responses
- Links can be deactivated without deleting them

### When to use shareable links vs. portal vs. staff entry

| Method | Best for |
|--------|----------|
| **Portal** | Active participants who have portal accounts and should see the survey in their dashboard |
| **Shareable link** | Community feedback, pre-intake screening, people without portal accounts |
| **Staff entry** | Participants who prefer to answer verbally while staff records their responses |

---

## Closing or Archiving a Survey

When you're done collecting responses:

1. Go to **Admin -> Surveys**
2. Click on the survey name
3. Click **Close**

A closed survey:
- Can no longer receive new responses
- No longer appears in the portal or assignment lists
- Existing responses are still viewable

You can also archive a survey from the survey's edit page by changing the status. Archived surveys are hidden from the main list but their data is preserved.

---

## Who Can Read Answers

On a participant's file, direct service staff and program managers can read survey answers. Front desk staff and executives cannot.

A survey does not belong to a program. Staff in **any** of the participant's programs can read the answers. Do not use surveys to collect information that only one program should see, such as a confidential program.

---

## Tips & Common Questions

### Can I edit a survey after participants have responded?

Yes, but be cautious. If you change question text or options, it may be harder to compare responses from before and after the change.

### Can a participant fill in the same survey more than once?

Staff can enter multiple responses on a participant's file. Through the portal, each assignment can only be completed once -- but you can assign the same survey again.

### Can I see scores or totals?

No. Surveys collect answers. To use a scored tool such as the PHQ-9, record it as an assessment on the participant's file.

### What happens if a participant closes the browser mid-survey?

Their answers are **auto-saved** as they go. When they return to the portal, they can pick up where they left off -- their partial answers will be pre-filled. Auto-save happens question by question, so even partially completed pages are preserved.

### What happens to responses if I delete a survey?

Responses are deleted along with the survey. If you want to stop collecting responses but keep the data, **close** the survey instead of deleting it.

### Can I make a survey bilingual?

Yes. When creating questions, there are French translation fields for the survey name, section titles, question text, and answer options. Participants who use KoNote in French will see the French versions.

### I have lots of questions -- is there a faster way than adding them one by one?

Yes! Use the **Import from CSV** feature. Prepare your questions in a spreadsheet, save it as CSV, and import it. See [Importing a Survey from CSV](#importing-a-survey-from-csv) for the format.

---

[Back to Admin Guide](index.md)
