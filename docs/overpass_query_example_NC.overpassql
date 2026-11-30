/*
This is an example Overpass query.
To get data from a specific area, you can use the area ID.
*/
/* Get to
https://overpass-turbo.eu/


*/
//***************************** */
// AREAS QUERY
//**************************** */

rel["name"="North Carolina"]["admin_level"="4"]["boundary"="administrative"];
out ids;
/*ID is 36000000000+ID_ouput, for NC is 36000224045*/

//*********************************** */
// TRANSMISSION LINES AND CABLES QUERY
//*********************************** */
/*
This is an example Overpass query.
*/
[out:json][timeout:500];
// fetch area “North Carolina - USA” to search in
area(3600224045)->.searchArea;


// gather results
(
  // query part for: “power=line and voltage between 220000 and 500000”
  node    ["power"="line" ](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);
  way     ["power"="line" ](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);
  relation["power"="line" ](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);

  // query part for: “power=cable and voltage between 220000 and 380000”
  node    ["power"="cable"](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);
  way     ["power"="cable"](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);
  relation["power"="cable"](if: t["voltage"] > 99999 && t["voltage"] < 500001)(area.searchArea);
);

// print results
out body;
>;
out skel qt;
//*********************************** */
// SUBSTATION QUERY
//*********************************** */

[out:json][timeout:500];
// fetch area “North Carolina” to search in
area(3600224045)->.searchArea;
(
  // query part for: “power=line and voltage between 99000 and 500000”
  node    ["power"="substation" ](area.searchArea);
  way     ["power"="substation" ](area.searchArea);
  relation["power"="substation" ](area.searchArea);

);

// print results
out body;
>;
out skel qt;