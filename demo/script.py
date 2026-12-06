"""Words for the demo video.

NARRATION: the voice-over (Indian English, female), spoken between live turns.
WORKER:    what the workers say into the app's (virtual) microphone. Replace any of them with
           your own recording: put demo/clips/<key>.wav / .m4a / .aac / .mp3 and re-run voice.py.

Edit the words here, then re-run demo/voice.py (only changed lines are re-synthesised).
Gemini's replies are NOT scripted: every answer in the video is live.
"""

# key, what the narrator says, subtitle on screen
NARRATION = [
    ("intro",
     "Safety rules live in long English documents. Plant workers think in Hindi and Tamil, with machines running, "
     "and rarely know why a rule exists.",
     "Safety rules live in English documents. Workers think in Hindi and Tamil."),
    ("ravi",
     "Ravi, a fitter, asks before cleaning a tank.",
     "Ravi, a fitter, asks before a tank cleaning job."),
    ("why",
     "Every answer comes from an approved procedure, with the incident behind the rule.",
     "Answers come only from approved SOPs, with the incident behind each rule."),
    ("permit",
     "Now a permit. He interrupts to change the time.",
     "He asks for a permit, and interrupts to change the time."),
    ("permit_done",
     "Nothing is written without a read-back and a spoken yes, enforced in code.",
     "Nothing is written without a spoken read-back and a yes. Enforced in code."),
    ("murugan",
     "Murugan reports a near miss in Tamil.",
     "Murugan, a press operator, reports a near miss in Tamil."),
    ("nm_done",
     "It becomes a structured English report, waiting for the safety officer.",
     "His Tamil becomes a structured English report, waiting for review."),
    ("officer",
     "Only the safety officer can approve it.",
     "Only the safety officer can approve. Workers report; they cannot approve."),
    ("servicenow",
     "Confirmed permits and approved reports land in ServiceNow, the system of record, with who raised them.",
     "Confirmed permits and approved reports land in ServiceNow, the system of record."),
    ("priya",
     "In a new session, the approved report is already part of the knowledge.",
     "New session: the approved report is now part of the knowledge."),
    ("close",
     "Zero wrong safety answers in eighteen test runs, and about one second to the first word. "
     "Policy Vault Voice, on Gemini Live.",
     "0 wrong answers in 18 runs · ~1 s to first word · rules enforced in code"),
]

# key, language code, speaker, what they say, English subtitle
WORKER = [
    ("w_tank", "hi-IN", "ravi", "टैंक तीन क्लीनिंग के लिए क्या चाहिए? सेकंड पर्सन ज़रूरी है?",
     "Ravi: “What do I need for Tank 3 cleaning? Is a second person required?”"),
    ("w_permit", "hi-IN", "ravi", "ठीक है। टैंक तीन क्लीनिंग का परमिट चाहिए, आज दो बजे, स्टैंडबाय सुरेश।",
     "Ravi: “OK. I need a permit for Tank 3 cleaning, today 2 pm, standby Suresh.”"),
    ("w_fix", "hi-IN", "ravi", "रुको, दो बजे नहीं, तीन बजे।",
     "Ravi: “Wait, not 2 pm, 3 pm.”"),
    ("w_yes", "hi-IN", "ravi", "हाँ, ठीक है।",
     "Ravi: “Yes, correct.”"),
    ("w_nm", "ta-IN", "murugan",
     "லைன் டூ பிரஸ் கிட்ட தரையில எண்ணெய் இருந்துச்சு, ஏணி வழுக்கிடுச்சு. நான் பிடிச்சுக்கிட்டேன், யாருக்கும் அடி இல்லை. "
     "உடனே எண்ணெயைத் துடைச்சிட்டோம்.",
     "Murugan: “Oil on the floor near the Line 2 press, the ladder slipped. I held on, nobody was hurt. "
     "We wiped the oil right away.”"),
    ("w_nm_more", "ta-IN", "murugan", "யாருக்கும் அடி இல்லை. உடனே எண்ணெயைத் துடைச்சிட்டோம். வேற ஒண்ணும் இல்லை.",
     "Murugan: “Nobody was hurt. We wiped the oil right away. Nothing else.”"),
    ("w_aamaa", "ta-IN", "murugan", "ஆமா, சரி.",
     "Murugan: “Yes, correct.”"),
    ("w_recent", "en-IN", "priya", "Any recent near misses near the Line 2 press?",
     "Priya: “Any recent near misses near the Line 2 press?”"),
]

NAR_KEYS = [k for k, _, _ in NARRATION]
WORKER_KEYS = [k for k, *_ in WORKER]
CAPTION = {k: c for k, _, c in NARRATION} | {k: c for k, *_, c in WORKER}
