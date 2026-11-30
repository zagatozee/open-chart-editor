import {beatAt,timeAt} from './model.js';

const pointFields=['time','t','start_time','startTime','end_time','endTime'];

function measureStarts(beats){
 const rows=beats.map((beat,index)=>beat.measure>=0?index:null).filter(index=>index!==null);
 if(!rows.length)throw Error('This beat map has no measure markers; shift by beats instead');
 return rows;
}

function measureShift(beats,amount){
 const starts=measureStarts(beats),firstWidth=starts[1]-starts[0]||beats[0].numerator||4,lastWidth=starts.length>1?starts.at(-1)-starts.at(-2):beats[starts.at(-1)].numerator||4;
 const widthAt=index=>index<0?firstWidth:index>=starts.length?lastWidth:starts[index+1]===undefined?lastWidth:starts[index+1]-starts[index];
 const position=beat=>{
  if(beat<starts[0]){const bar=Math.floor((beat-starts[0])/firstWidth);return {bar,fraction:(beat-(starts[0]+bar*firstWidth))/firstWidth};}
  let lo=0,hi=starts.length;while(lo<hi){const mid=(lo+hi)>>>1;if(starts[mid]<=beat)lo=mid+1;else hi=mid;}
  const bar=lo-1,width=widthAt(bar);return {bar,fraction:(beat-starts[bar])/width};
 };
 return time=>{
  const {bar,fraction}=position(beatAt(beats,time)),destination=bar+amount;
  const start=destination<0?starts[0]+destination*firstWidth:destination>=starts.length?starts.at(-1)+(destination-starts.length+1)*lastWidth:starts[destination];
  return timeAt(beats,start+fraction*widthAt(destination));
 };
}

function shiftRecords(rows,shiftTime){
 if(!Array.isArray(rows))return;
 for(const row of rows)if(row&&typeof row==='object')for(const field of pointFields)if(Number.isFinite(row[field]))row[field]=shiftTime(row[field]);
}

function shiftOwner(owner,shiftTime){
 if(!owner||typeof owner!=='object')return;
 shiftRecords(owner.notes,shiftTime);shiftRecords(owner.chords,shiftTime);
 for(const chord of owner.chords||[])shiftRecords(chord.notes,shiftTime);
 for(const field of ['anchors','handshapes','handShapes','phrases','phraseIterations','phrase_iterations','sections','time_signatures','timeSignatures','toneChanges'])shiftRecords(owner[field],shiftTime);
 shiftRecords(owner.tones?.changes,shiftTime);
}

export function shiftArrangement(arrangement,beats,amount,unit='beats'){
 if(!Number.isInteger(amount)||Math.abs(amount)>9999)throw Error('Shift amount must be a whole number from -9999 to 9999');
 if(!['beats','measures'].includes(unit))throw Error('Choose beats or measures');
 if(!amount)return arrangement;
 const shiftTime=unit==='measures'?measureShift(beats,amount):time=>timeAt(beats,beatAt(beats,time)+amount);
 const shifted=structuredClone(arrangement);
 shiftOwner(shifted,shiftTime);
 for(const level of shifted.difficulties||[])shiftOwner(level,shiftTime);
 if(shifted._wire)shiftOwner(shifted._wire,shiftTime);
 const times=[];
 const collect=owner=>{
  if(!owner||typeof owner!=='object')return;
  for(const field of ['notes','chords','anchors','handshapes','handShapes','phrases','phraseIterations','phrase_iterations','sections','time_signatures','timeSignatures','toneChanges'])for(const row of owner[field]||[])for(const name of pointFields)if(Number.isFinite(row?.[name]))times.push(row[name]);
  for(const chord of owner.chords||[])for(const row of chord.notes||[])for(const name of pointFields)if(Number.isFinite(row?.[name]))times.push(row[name]);
  for(const row of owner.tones?.changes||[])for(const name of pointFields)if(Number.isFinite(row?.[name]))times.push(row[name]);
 };
 collect(shifted);for(const level of shifted.difficulties||[])collect(level);if(shifted._wire)collect(shifted._wire);
 if(times.some(time=>time< -1e-9))throw Error('That shift would move arrangement data before time zero. Use a smaller shift or extend the song first');
 return shifted;
}
