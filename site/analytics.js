/* Google Analytics. Kept in its own file so the pages' security policy can stay strict.
   Google signals and ad personalization are off: the sites count visits and
   nothing else, as the privacy page says, and no request goes to doubleclick.net. */
window.dataLayer = window.dataLayer || [];
function gtag() { dataLayer.push(arguments); }
gtag('js', new Date());
gtag('config', '{{ANALYTICS}}', { allow_google_signals: false, allow_ad_personalization_signals: false });
