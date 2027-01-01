// Keep old /directory bookmarks working after Directory sync moved into the console shell.
const hash = location.hash;
if (hash === "#connect") location.replace("/#connect");
else if (hash === "#gmailPush") location.replace("/#gmailPush");
else if (hash === "#serverRule" || hash === "#serverRuleGoogle") location.replace(`/${hash}`);
else location.replace("/#sync");
