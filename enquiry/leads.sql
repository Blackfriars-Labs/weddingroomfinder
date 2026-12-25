-- How many couples' messages the site has sent to each council.
SELECT council_id AS council,
       COUNT(*) AS enquiries,
       COUNT(DISTINCT room_id) AS rooms_asked_about,
       DATE(MIN(sent_at) / 1000, 'unixepoch') AS first_enquiry,
       DATE(MAX(sent_at) / 1000, 'unixepoch') AS latest_enquiry
FROM enquiries
GROUP BY council_id
ORDER BY enquiries DESC;
